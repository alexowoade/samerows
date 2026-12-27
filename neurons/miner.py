"""Blue/Red miner service for SameRows NetUID 746 (Bittensor testnet).

Blue: self-verifying candidate search. Rule transforms propose
candidates; each is validated in the miner's own sandbox against
edge-case micro-databases synthesized from the task DDL, and only
the lowest-logical-work survivor is submitted. Echo fallback earns
zero, honestly. An optional LLM proposer (SAMEROWS_LLM_MINER=1,
default off) adds candidates labelled ['llm_proposal']; an LLM
candidate can win only after the same sandbox evaluation plus a Red
self-check (find_counterexample must find no break), so the LLM is a
proposer, never an authority.
Red: schema-agnostic counterexample synthesizer (samerows.red_engine),
verified and shrunk in the sandbox before return.
Run: uvicorn neurons.miner:app --port 8091
"""
from __future__ import annotations

import os

from fastapi import FastAPI, Request
from pydantic import BaseModel

from neurons.chain import env_config

from samerows.red_engine import candidate_databases, find_counterexample, parse_ddl
from samerows.sandbox import evaluate_rewrite, original_work
from samerows.transforms import candidates, rewrite

app = FastAPI(title="SameRows miner", version="0.4.0")
_cfg = env_config()
if os.environ.get("SAMEROWS_REQUIRE_AUTH", "").lower() in ("1", "true"):
    from neurons.auth import (add_auth_middleware,
                              authorized_hotkeys_from_env,
                              sr25519_verifier)
    # Fail closed: with auth required, only validator-permit hotkeys
    # in SAMEROWS_VALIDATOR_HOTKEYS may drive commits/reveals. An
    # unset allowlist authorizes nobody (empty set), never everybody.
    add_auth_middleware(
        app, sr25519_verifier,
        authorized_hotkeys=authorized_hotkeys_from_env() or set())


class BlueTask(BaseModel):
    original_sql: str
    ddl: list[str] = []
    allowed_tables: list[str] = []


class RedTask(BaseModel):
    original_sql: str
    target_sql: str
    ddl: list[str]
    allowed_tables: list[str]


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "service": "samerows-miner",
            "chain": "bittensor_testnet", "network": _cfg["network"],
            "netuid": _cfg["netuid"], "dry_run": _cfg["dry_run"],
            "llm_miner": llm_enabled()}


def _literal(value) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, (int, float)):
        return repr(value)
    return "'" + str(value).replace("'", "''") + "'"


def _edge_databases(ddl: list[str]) -> list[list[str]]:
    """DDL-only plus synthesized micro-databases as setup SQL.

    Values here are miner-generated from its own schema model, escaped
    as literals; untrusted Red rows never take this path (they travel
    structurally to the worker).
    """
    databases = [list(ddl)]
    schema = parse_ddl(ddl)
    if not schema:
        return databases
    seen = set()
    # Round-robin across bug classes so null_injection/boundary
    # candidates are not truncated away on wider schemas.
    by_class: dict[str, list] = {}
    for pattern, rows in candidate_databases(schema):
        by_class.setdefault(pattern.split(":")[0], []).append(rows)
    sampled = []
    while len(sampled) < 14 and any(by_class.values()):
        for rows_list in by_class.values():
            if rows_list and len(sampled) < 14:
                sampled.append(rows_list.pop(0))
    for rows in sampled:
        setup = list(ddl)
        for table, table_rows in rows.items():
            for row in table_rows:
                setup.append(
                    f"INSERT INTO {table} VALUES "
                    f"({', '.join(_literal(v) for v in row)})")
        key = tuple(setup)
        if key not in seen:
            seen.add(key)
            databases.append(setup)
    return databases


# --- Optional LLM proposer -------------------------------------------
# Default OFF. Enable with SAMEROWS_LLM_MINER=1 plus a provider:
#   SAMEROWS_LLM_PROVIDER=mock          deterministic, offline (tests/CI)
#   SAMEROWS_LLM_API_URL + SAMEROWS_LLM_API_KEY
#                                       OpenAI-compatible chat-completions
#                                       endpoint; key read from env only,
#                                       never logged or returned
#   set_llm_provider(callable)          in-process injection (tests);
#                                       setting one is itself the opt-in
# A provider is callable(task: BlueTask) -> str | list[str] |
# {"rewrite_sql": str} | list[dict] | None. Proposals are untrusted:
# blue_search sandbox-evaluates them like rule candidates and, before
# one can win, Red-checks it with find_counterexample.
_LLM_MAX_PROPOSALS = 4
_llm_provider_override = None


def llm_enabled() -> bool:
    return os.environ.get("SAMEROWS_LLM_MINER", "").lower() in (
        "1", "true", "yes")


def set_llm_provider(provider):
    """Inject (or clear, with None) the LLM provider callable.

    Returns the previous override so tests can restore it. An injected
    provider counts as opting in even without SAMEROWS_LLM_MINER,
    because only in-process code can set it; with neither env flag nor
    override the LLM path is fully off.
    """
    global _llm_provider_override
    previous = _llm_provider_override
    _llm_provider_override = provider
    return previous


def _mock_llm_provider(task: BlueTask) -> list[str]:
    """Offline deterministic stand-in: propose the rule rewrite.

    Exists so the LLM plumbing (labelling, sandbox + Red gating) is
    exercised in tests/CI with no network and no API key. It is not a
    model and claims no capability beyond the transforms.
    """
    result = rewrite(task.original_sql, task.ddl or None)
    return [result["rewrite_sql"]] if result["transform_applied"] else []


def _http_llm_provider(task: BlueTask) -> list[str]:
    """Real provider, only constructed when URL+KEY env are present."""
    import httpx

    url = os.environ["SAMEROWS_LLM_API_URL"]
    api_key = os.environ["SAMEROWS_LLM_API_KEY"]
    prompt = (
        "Rewrite this DuckDB SQL query to return exactly the same rows "
        "and column types with less work. Use only these tables: "
        f"{', '.join(task.allowed_tables)}. DDL:\n"
        + "\n".join(task.ddl)
        + f"\nOriginal query:\n{task.original_sql}\n"
        "Reply with one SQL SELECT statement only, no explanation, "
        "no DDL or DML.")
    response = httpx.post(
        url,
        headers={"Authorization": f"Bearer {api_key}",
                 "content-type": "application/json"},
        json={"model": os.environ.get("SAMEROWS_LLM_MODEL", "default"),
              "temperature": 0,
              "messages": [{"role": "user", "content": prompt}]},
        timeout=float(os.environ.get("SAMEROWS_LLM_TIMEOUT_S", "30")))
    response.raise_for_status()
    content = response.json()["choices"][0]["message"]["content"]
    return [content]


def _resolve_llm_provider(provider=None):
    if provider is not None:
        return provider
    if _llm_provider_override is not None:
        return _llm_provider_override
    if not llm_enabled():
        return None
    if os.environ.get("SAMEROWS_LLM_PROVIDER", "").lower() == "mock":
        return _mock_llm_provider
    if os.environ.get("SAMEROWS_LLM_API_URL") \
            and os.environ.get("SAMEROWS_LLM_API_KEY"):
        return _http_llm_provider
    return None


def _clean_proposal(text) -> str:
    sql = str(text or "").strip()
    if sql.startswith("```"):
        lines = sql.splitlines()
        lines = lines[1:-1] if len(lines) > 2 \
            and lines[-1].strip() == "```" else lines[1:]
        sql = "\n".join(lines).strip()
    return sql.rstrip(";").strip()


def llm_candidates(task: BlueTask, provider=None) -> list[dict]:
    """LLM proposals as candidate dicts labelled ['llm_proposal'].

    Empty when the LLM miner is off and no provider is injected, when
    enabled but no provider is configured, or when the provider fails
    (a proposer outage must never crash the miner or leak its error,
    which could carry endpoint detail). Echoes of the original and
    duplicates are dropped; at most _LLM_MAX_PROPOSALS are returned.
    Nothing here is trusted: blue_search verifies before any win.
    """
    resolved = _resolve_llm_provider(provider)
    if resolved is None:
        return []
    try:
        raw = resolved(task)
    except Exception:
        return []
    if raw is None:
        return []
    if isinstance(raw, (str, dict)):
        raw = [raw]
    out, seen = [], set()
    for item in raw:
        sql = _clean_proposal(
            item.get("rewrite_sql") if isinstance(item, dict) else item)
        if not sql or sql == task.original_sql.strip().rstrip(";") \
                or sql in seen:
            continue
        seen.add(sql)
        out.append({"rewrite_sql": sql, "transforms": ["llm_proposal"]})
        if len(out) >= _LLM_MAX_PROPOSALS:
            break
    return out


def blue_search(task: BlueTask) -> dict:
    if not task.ddl or not task.allowed_tables:
        return rewrite(task.original_sql, task.ddl or None)
    allowed = {t.lower() for t in task.allowed_tables}
    databases = _edge_databases(task.ddl)
    try:
        baseline = original_work(task.original_sql, databases)
    except ValueError:
        return rewrite(task.original_sql, task.ddl)
    evaluated = []
    best = None
    # Rule candidates first, then LLM proposals (empty unless enabled
    # or a provider is injected). Both go through the same sandbox
    # evaluation; an LLM proposal additionally must survive a Red
    # self-check before it can win. The Red check runs only when the
    # proposal would actually win, to avoid paying its cost for
    # proposals that lose on work anyway.
    all_candidates = candidates(task.original_sql, task.ddl) \
        + llm_candidates(task)
    for cand in all_candidates:
        is_llm = cand["transforms"] == ["llm_proposal"]
        ev = evaluate_rewrite(task.original_sql, cand["rewrite_sql"],
                              databases, allowed)
        entry = {"transforms": cand["transforms"],
                 "valid": ev.valid, "reason": ev.reason,
                 "logical_work": ev.logical_work}
        if is_llm:
            entry["red_self_check"] = "not_run"
        evaluated.append(entry)
        if not (ev.valid and ev.logical_work < baseline):
            continue
        if best is not None and ev.logical_work >= best[0]:
            continue
        if is_llm:
            break_found = find_counterexample(
                task.original_sql, cand["rewrite_sql"],
                list(task.ddl), allowed)
            if break_found is not None:
                entry["valid"] = False
                entry["reason"] = "red_self_check_break"
                entry["red_self_check"] = \
                    f"break:{break_found.get('pattern')}"
                continue
            entry["red_self_check"] = "passed"
        best = (ev.logical_work, cand)
    if best is None:
        return {"rewrite_sql": task.original_sql,
                "transform_applied": False, "transforms": [],
                "note": "no candidate survived self-verification, "
                        "echoing original (earns zero)",
                "candidates_evaluated": evaluated,
                "baseline_work": baseline}
    work, cand = best
    note = "self-verified lowest-work candidate"
    if cand["transforms"] == ["llm_proposal"]:
        note += " (llm_proposal, sandbox + red self-check passed)"
    return {"rewrite_sql": cand["rewrite_sql"],
            "transform_applied": True,
            "transforms": cand["transforms"],
            "note": note,
            "candidates_evaluated": evaluated,
            "baseline_work": baseline, "logical_work": work}


@app.post("/blue/rewrite")
def blue_rewrite(task: BlueTask) -> dict:
    return blue_search(task)


@app.post("/red/counterexample")
def red_counterexample(task: RedTask) -> dict:
    result = find_counterexample(task.original_sql, task.target_sql,
                                 list(task.ddl), task.allowed_tables)
    if result is None:
        return {"rows_by_table": {}, "pattern": None, "verified": False,
                "found": False}
    return {**result, "found": True}


# --- Commit-reveal endpoints -------------------------------------------
# Miner computes the payload at commit time, keeps salt+payload in
# memory, returns only the commit hash. Reveal returns salt+payload;
# the validator checks it hashes to the recorded commit, so a miner
# cannot change its answer after seeing hidden data or rivals.
import hashlib as _hashlib
import json as _json
import secrets as _secrets

from samerows.sandbox import commit_hash as _commit_hash

_commits: dict[str, dict] = {}


class BlueCommitTask(BlueTask):
    uid: int
    round_id: str


class RedCommitTask(RedTask):
    uid: int
    round_id: str
    target_canonical_hash: str


class RevealTask(BaseModel):
    uid: int
    round_id: str
    role: str
    target_canonical_hash: str = ""


def _requester_hotkey(request) -> str | None:
    return getattr(getattr(request, "state", None), "hotkey", None)


def _commit_key(role: str, uid: int, round_id: str,
                requester_hotkey: str | None = None,
                target_canonical_hash: str = "") -> str:
    # Keyed by requesting validator hotkey and (for Red) target, so
    # a second validator or a second target in the same round does
    # not overwrite the first commit and orphan its reveal.
    return (f"{role}:{round_id}:{uid}:"
            f"{requester_hotkey or ''}:{target_canonical_hash or ''}")


def _store_commit(role: str, uid: int, round_id: str, payload_obj,
                  requester_hotkey: str | None = None,
                  target_canonical_hash: str = "") -> dict:
    payload = _json.dumps(payload_obj, sort_keys=True)
    salt = _secrets.token_hex(16)
    digest = _commit_hash(uid, salt, payload)
    _commits[_commit_key(role, uid, round_id, requester_hotkey,
                         target_canonical_hash)] = {
        "salt": salt, "payload": payload, "digest": digest,
        # Reveal is bound to the hotkey that requested this commit.
        "requester_hotkey": requester_hotkey}
    return {"commit_hash": digest, "uid": uid, "role": role}


@app.post("/blue/commit")
def blue_commit(task: BlueCommitTask, request: Request) -> dict:
    result = blue_search(task)
    return _store_commit("blue", task.uid, task.round_id,
                         {"rewrite_sql": result["rewrite_sql"]},
                         _requester_hotkey(request))


@app.post("/red/commit")
def red_commit(task: RedCommitTask, request: Request) -> dict:
    result = find_counterexample(task.original_sql, task.target_sql,
                                 list(task.ddl), task.allowed_tables)
    rows = result["rows_by_table"] if result else {}
    stored = _store_commit("red", task.uid, task.round_id, {
        "target_canonical_hash": task.target_canonical_hash,
        "rows_by_table": rows}, _requester_hotkey(request),
        target_canonical_hash=task.target_canonical_hash)
    return {**stored, "found": bool(result),
            "target_canonical_hash": task.target_canonical_hash}


@app.post("/reveal")
def reveal(task: RevealTask, request: Request) -> dict:
    key = _commit_key(task.role, task.uid, task.round_id,
                      _requester_hotkey(request),
                      task.target_canonical_hash)
    entry = _commits.get(key)
    if entry is None:
        # A commit exists for this role/round/uid under a different
        # requester hotkey: that is a steal attempt, not absence.
        prefix = f"{task.role}:{task.round_id}:{task.uid}:"
        others = [v for k, v in _commits.items()
                  if k.startswith(prefix)]
        if others and any(
                v.get("requester_hotkey") is not None
                and v.get("requester_hotkey")
                != _requester_hotkey(request) for v in others):
            return {"revealed": False,
                    "reason": "reveal_hotkey_mismatch"}
    if entry is None and task.role == "red" \
            and not task.target_canonical_hash:
        # Legacy reveal without target: accept only if unambiguous.
        matches = [k for k in _commits
                   if k.startswith(f"red:{task.round_id}:{task.uid}:")]
        if len(matches) == 1:
            key = matches[0]
            entry = _commits.get(key)
    if entry is None:
        return {"revealed": False, "reason": "no_commit_stored"}
    bound = entry.get("requester_hotkey")
    if bound is not None and _requester_hotkey(request) != bound:
        # Do NOT pop: a steal attempt must not delete the commit or
        # trigger the real validator's non-reveal penalty.
        return {"revealed": False, "reason": "reveal_hotkey_mismatch"}
    _commits.pop(key, None)
    return {"revealed": True, "salt": entry["salt"],
            "payload": entry["payload"]}
