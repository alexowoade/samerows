"""SameRows optimization gateway (Layer 7).

Run: uvicorn gateway.app:app --port 8092
Honest scope: synchronous compute, in-memory jobs and rate limiting,
no auth, no billing, no persistence. A demo/self-host front door to
the same Blue search the miner runs, not a production SaaS.
"""
