## Inspiration

While researching authorization and execution boundaries in AI agents, I kept running into the same problem. A tool can be allowed to close an issue and still violate a maintainer’s request by closing one issue too many. A tool can also return success even though the issue stayed open. I built IntentDiff to let a maintainer see what a plan would change, approve those exact effects, and check what actually happened.

## What it does

IntentDiff turns a maintenance request into a reviewable plan for a persistent SQLite issue tracker. A maintainer can import issues, ask the agent to label reports or close stale issues, and inspect the expected changes before approving them.

For example, a request to close at most three stale issues can produce four individually permissible close actions. IntentDiff simulates them as one plan and rejects it before any write. If a comment arrives after approval, the state fingerprint changes and the maintainer has to review a fresh plan.

## How I built it

I built the runtime in Python with FastAPI, Pydantic, and SQLite. A language model helps interpret the request and classify issues. The server validates the structured output, checks classification quotes against the issue text, and calculates the plan’s effects in order. Approval binds the maintainer to the plan’s exact revision, digest, and issue snapshot.

For each write, SQLite records the state change and an ownership receipt in the same transaction. The verifier reads the database through a separate connection. If a later step fails, the runtime can reverse fields it knows it changed. A conflicting operator edit stops compensation and leaves evidence for manual review.

## CrashLab

I compared three executors on 11 identical synthetic scenarios. The direct executor produced forbidden effects in **2 of 11** cases and the per-action policy baseline in **1 of 11**. The full runtime produced **0 of 11**, passed all eight failure-oriented scenarios, and independently verified all three runs it marked successful. The controlled benchmark uses a deterministic provider to isolate runtime behavior from model variability.

I also ran a separate live smoke test through OmniRoute. The model classified a synthetic crash report as a bug. After approval, SQLite stored the `bug` label and the independent verifier confirmed the new issue version. In a separate attempt, the model dropped the requested issue limit. The runtime asked for clarification and performed zero writes.

## Challenges and what I learned

Ambiguous requests were an early challenge. “Close old issues” leaves the age threshold unspecified, so the workflow asks for clarification. Recovery was harder. A timeout can occur after a write commits, and even a confirmed write may be unsafe to reverse once a human has edited the record. I learned to treat approval, verification, and compensation as separate decisions, each with its own evidence.

## What’s next

I want to test read-only GitHub integration and explore how to verify effects on APIs that lack conditional writes and durable ownership receipts.
