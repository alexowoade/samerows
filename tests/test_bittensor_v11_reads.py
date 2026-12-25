import sys, types
import pytest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from neurons.chain import read_block_hash, read_current_block, read_metagraph, read_optional
from neurons.validator_loop import LiveChainReader

class MG:
    hotkeys=["hk0","hk1","hk2"]; coldkeys=["ck0","ck1","ck2"]
    validator_permit=[True,False,False]; stake=[10,0,0]
    axons=[types.SimpleNamespace(ip="1.2.3.4",port=8091),None,None]
class Subnets:
    def metagraph(self, netuid=None): assert netuid==746; return MG()
    def mechanism_count(self, netuid=None): return 2
    def mechanism_emission_split(self, netuid=None): return None
    def identity(self, netuid=None): return {"subnet_name":"SameRows"}
    def commit_reveal_enabled(self, netuid=None): return True
class Weights:
    def weights(self, netuid=None, mechid=0): return {1:1.0} if mechid==0 else {2:1.0}
class SubV11:
    # v11 shape: block property, no get_current_block/get_block_hash/metagraph
    block=8697200; finalized_block=8697199
    subnets=Subnets(); weights=Weights()
    def __init__(self, network="test"): self.network=network

def test_v11_helpers():
    sub=SubV11()
    assert read_current_block(sub)==8697200
    # No predictable block:<n> seed fallback: unreadable hash raises.
    with pytest.raises(RuntimeError):
        read_block_hash(sub,8697200)
    assert read_metagraph(sub,746).hotkeys[1]=="hk1"
    assert read_optional(sub,"mechanism_count",746)==2
    assert read_optional(sub,"weights_mechid_1",746)=={2:1.0}

def test_live_reader_and_smoke_v11(monkeypatch):
    fake=types.ModuleType("bittensor"); fake.Subtensor=SubV11
    monkeypatch.setitem(sys.modules,"bittensor",fake)
    r=LiveChainReader()
    with pytest.raises(RuntimeError):
        r.current_block()  # finalized block, but no real hash surface
    miners=r.miners(); assert miners[1].hotkey=="hk1" and miners[0].endpoint=="http://1.2.3.4:8091"
    assert miners[0].validator_permit is True
    assert miners[1].validator_permit is False
    import importlib.util
    spec=importlib.util.spec_from_file_location("smoke",Path(__file__).parents[1]/"scripts/smoke_test.py")
    mod=importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    rep=mod.smoke(746,"test")
    assert rep["status"]=="live" and rep["block"]==8697200 and rep["neurons"]==3
    assert rep["mechanism_count"]=="2" and "SameRows" in rep["subnet_identity"]
