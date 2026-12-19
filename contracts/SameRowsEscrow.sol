// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

/// @title SameRowsEscrow
/// @notice Minimal escrow for paid SameRows optimization jobs on the
///         Subtensor EVM (testnet chain 945 first). A payer locks a fee
///         against a job's query hash (known before work starts); a
///         validator attests settlement supplying payee + receipt
///         hash; funds split
///         between the payee (miner/optimizer), a buyback address and
///         a treasury address by basis points. If nobody settles
///         before the deadline, the payer reclaims the full amount.
///
///         NOT DEPLOYED. Deployment is pending Alex's explicit word and
///         funds. See contracts/README.md.
///
/// @dev No external imports on purpose: the whole money path is
///      auditable in this one file.

/// @notice INTERFACE ASSUMPTION, TO CONFIRM BEFORE ANY DEPLOYMENT:
///         assumed Subtensor EVM metagraph precompile at 0x0802.
///         Address and ABI are UNVERIFIED placeholders: confirm both
///         via `btcli evm abi` (and live chain docs/source) before
///         deployment. Nothing in the money path calls it; it is a
///         read-only passthrough. No claim is made that 0x0802 or
///         this ABI is correct today.
interface IMetagraph {
    function getHotkey(uint16 netuid, uint16 uid)
        external view returns (bytes32);
    function getColdkey(uint16 netuid, uint16 uid)
        external view returns (bytes32);
    function getStake(uint16 netuid, bytes32 hotkey)
        external view returns (uint256);
}

/// @notice INTERFACE ASSUMPTION, TO CONFIRM BEFORE ANY DEPLOYMENT:
///         assumed Gamma/emissions precompile at 0x0814. Address and
///         ABI are UNVERIFIED placeholders: confirm both via
///         `btcli evm abi` before deployment or relying on any value.
///         No claim is made that 0x0814 or this ABI is correct today.
interface IGamma {
    function getSubnetEmission(uint16 netuid)
        external view returns (uint256);
    function getAlphaPrice(uint16 netuid)
        external view returns (uint256);
}

contract SameRowsEscrow {
    enum Status { None, Locked, Settled, Refunded }

    struct Job {
        address payer;
        address payee; // set at settle time by the validator
        uint256 amount;
        bytes32 queryHash; // locked at open: hash of SQL + schema DDL
        bytes32 receiptHash; // set at settle time by the validator
        uint64 deadline;
        Status status;
    }

    address public owner;
    address public validator;
    address public treasury;
    address public buyback;
    /// @notice Split of each settled fee, in basis points. The payee
    ///         receives the remainder: 10000 - treasuryBps - buybackBps.
    uint16 public treasuryBps;
    uint16 public buybackBps;

    /// @notice Assumed precompile addresses, TO CONFIRM via
    ///         `btcli evm abi` before any deployment (see interface
    ///         notes above). Owner can override via setPrecompiles
    ///         once the real addresses are confirmed.
    address public constant METAGRAPH_PRECOMPILE = address(0x0802);
    address public constant GAMMA_PRECOMPILE = address(0x0814);
    IMetagraph public metagraph;
    IGamma public gamma;

    mapping(bytes32 => Job) public jobs;

    uint256 private _lock; // reentrancy guard: 1 = free, 2 = entered

    event JobLocked(bytes32 indexed jobId, address indexed payer,
                    uint256 amount, bytes32 queryHash, uint64 deadline);
    event JobSettled(bytes32 indexed jobId, address indexed payee,
                     uint256 payeeAmount, uint256 buybackAmount,
                     uint256 treasuryAmount, bytes32 receiptHash);
    event JobRefunded(bytes32 indexed jobId, address indexed payer,
                      uint256 amount);
    event ValidatorSet(address indexed validator);
    event RoutingSet(address treasury, address buyback,
                     uint16 treasuryBps, uint16 buybackBps);
    event PrecompilesSet(address metagraph, address gamma);
    event OwnershipTransferred(address indexed previousOwner,
                               address indexed newOwner);

    error NotOwner();
    error NotValidator();
    error ZeroAddress();
    error ZeroAmount();
    error JobExists();
    error JobNotLocked();
    error ReceiptMismatch();
    error TimeoutTooShort();
    error EmptyQueryHash();
    error DeadlineNotReached();
    error BadSplit();
    error TransferFailed();
    error Reentrant();
    error PrecompileUnset();

    modifier onlyOwner() {
        if (msg.sender != owner) revert NotOwner();
        _;
    }

    modifier onlyValidator() {
        if (msg.sender != validator) revert NotValidator();
        _;
    }

    modifier nonReentrant() {
        if (_lock == 2) revert Reentrant();
        _lock = 2;
        _;
        _lock = 1;
    }

    constructor(address validator_, address treasury_,
                address buyback_, uint16 treasuryBps_,
                uint16 buybackBps_) {
        if (validator_ == address(0) || treasury_ == address(0)
                || buyback_ == address(0)) revert ZeroAddress();
        if (uint256(treasuryBps_) + uint256(buybackBps_) > 10_000) {
            revert BadSplit();
        }
        owner = msg.sender;
        validator = validator_;
        treasury = treasury_;
        buyback = buyback_;
        treasuryBps = treasuryBps_;
        buybackBps = buybackBps_;
        metagraph = IMetagraph(METAGRAPH_PRECOMPILE);
        gamma = IGamma(GAMMA_PRECOMPILE);
        _lock = 1;
    }

    // --- admin ---------------------------------------------------------

    function setValidator(address validator_) external onlyOwner {
        if (validator_ == address(0)) revert ZeroAddress();
        validator = validator_;
        emit ValidatorSet(validator_);
    }

    function setRouting(address treasury_, address buyback_,
                        uint16 treasuryBps_, uint16 buybackBps_)
        external onlyOwner {
        if (treasury_ == address(0) || buyback_ == address(0)) {
            revert ZeroAddress();
        }
        if (uint256(treasuryBps_) + uint256(buybackBps_) > 10_000) {
            revert BadSplit();
        }
        treasury = treasury_;
        buyback = buyback_;
        treasuryBps = treasuryBps_;
        buybackBps = buybackBps_;
        emit RoutingSet(treasury_, buyback_, treasuryBps_, buybackBps_);
    }

    function setPrecompiles(address metagraph_, address gamma_)
        external onlyOwner {
        metagraph = IMetagraph(metagraph_);
        gamma = IGamma(gamma_);
        emit PrecompilesSet(metagraph_, gamma_);
    }

    function transferOwnership(address newOwner) external onlyOwner {
        if (newOwner == address(0)) revert ZeroAddress();
        emit OwnershipTransferred(owner, newOwner);
        owner = newOwner;
    }

    // --- money path ------------------------------------------------------

    /// @notice Open a job by locking its fee against `queryHash`
    ///         (hash of the SQL + schema DDL, known before work
    ///         starts). Payee and receipt hash do not exist yet;
    ///         the validator supplies both at settle time.
    function open(bytes32 jobId, bytes32 queryHash,
                  uint64 timeoutSeconds) external payable nonReentrant {
        _open(jobId, queryHash, timeoutSeconds);
    }

    /// @notice Alias for open().
    function lock(bytes32 jobId, bytes32 queryHash,
                  uint64 timeoutSeconds) external payable nonReentrant {
        _open(jobId, queryHash, timeoutSeconds);
    }

    function _open(bytes32 jobId, bytes32 queryHash,
                   uint64 timeoutSeconds) internal {
        if (queryHash == bytes32(0)) revert EmptyQueryHash();
        if (timeoutSeconds < 60) revert TimeoutTooShort();
        if (msg.value == 0) revert ZeroAmount();
        if (jobs[jobId].status != Status.None) revert JobExists();
        uint64 deadline = uint64(block.timestamp) + timeoutSeconds;
        jobs[jobId] = Job({
            payer: msg.sender,
            payee: address(0),
            amount: msg.value,
            queryHash: queryHash,
            receiptHash: bytes32(0),
            deadline: deadline,
            status: Status.Locked
        });
        emit JobLocked(jobId, msg.sender, msg.value, queryHash, deadline);
    }

    /// @notice Validator attestation: settle a locked job, supplying
    ///         the winning payee and the verification receipt hash.
    ///         Splits the fee between payee, buyback and treasury.
    ///         Whether the receipt represents a truly verified
    ///         rewrite is the validator's off-chain attestation.
    function settle(bytes32 jobId, address payee, bytes32 receiptHash)
        external onlyValidator nonReentrant {
        Job storage job = jobs[jobId];
        if (job.status != Status.Locked) revert JobNotLocked();
        if (payee == address(0)) revert ZeroAddress();
        if (receiptHash == bytes32(0)) revert ReceiptMismatch();

        uint256 amount = job.amount;
        job.status = Status.Settled; // effects before interactions
        job.amount = 0;
        job.payee = payee;
        job.receiptHash = receiptHash;

        uint256 treasuryAmount = (amount * treasuryBps) / 10_000;
        uint256 buybackAmount = (amount * buybackBps) / 10_000;
        uint256 payeeAmount = amount - treasuryAmount - buybackAmount;

        _send(payee, payeeAmount);
        _send(buyback, buybackAmount);
        _send(treasury, treasuryAmount);
        emit JobSettled(jobId, payee, payeeAmount, buybackAmount,
                        treasuryAmount, receiptHash);
    }

    /// @notice After the deadline, anyone may trigger the refund; the
    ///         full locked amount returns to the payer.
    function refund(bytes32 jobId) external nonReentrant {
        Job storage job = jobs[jobId];
        if (job.status != Status.Locked) revert JobNotLocked();
        if (block.timestamp < job.deadline) revert DeadlineNotReached();

        uint256 amount = job.amount;
        address payer = job.payer;
        job.status = Status.Refunded;
        job.amount = 0;

        _send(payer, amount);
        emit JobRefunded(jobId, payer, amount);
    }

    function _send(address to, uint256 amount) internal {
        if (amount == 0) return;
        (bool ok, ) = to.call{value: amount}("");
        if (!ok) revert TransferFailed();
    }

    // --- read-only precompile passthroughs (assumed interfaces) ---------

    function metagraphHotkey(uint16 netuid, uint16 uid)
        external view returns (bytes32) {
        if (address(metagraph) == address(0)) revert PrecompileUnset();
        return metagraph.getHotkey(netuid, uid);
    }

    /// @notice Read subnet emission state via the assumed IGamma
    ///         precompile (0x0814, TO CONFIRM via `btcli evm abi`).
    ///         Read-only; never used in the money path.
    function subnetState(uint16 netuid)
        external view returns (uint256 emission, uint256 alphaPrice) {
        if (address(gamma) == address(0)) revert PrecompileUnset();
        emission = gamma.getSubnetEmission(netuid);
        alphaPrice = gamma.getAlphaPrice(netuid);
    }

    function gammaSubnetEmission(uint16 netuid)
        external view returns (uint256) {
        if (address(gamma) == address(0)) revert PrecompileUnset();
        return gamma.getSubnetEmission(netuid);
    }
}
