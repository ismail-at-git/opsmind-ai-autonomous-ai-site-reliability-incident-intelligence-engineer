# Learning note 2: identity, tenant isolation and the job queue

## What they do

People sign in, create incidents and start runs. A separate worker process picks up each run. The only run type today is a **queue check**, which tests the worker and uses no AI.

**Why PostgreSQL as the queue instead of Redis?** The run, its job and its first event are saved in one transaction. There is no moment when a run exists but its job was lost.

## Walkthrough: a worker dies

1. The worker claims a job. The claim sets a lease of 30 seconds and raises the *fencing token* to 1.
2. It saves step 1, then the process is killed.
3. No more heartbeats arrive, so the lease expires.
4. Another worker claims the job. The token becomes 2.
5. It sees that step 1 is already saved, skips it and continues.
6. If the first worker was only frozen and wakes up, its writes carry token 1 and are refused.

## Internals that matter

- **Row-level security:** each transaction sets one tenant. Without it, PostgreSQL returns no rows, even if the code forgets a filter.
- **Tenant in foreign keys:** an incident cannot point to another tenant's service.
- **`claim_job`** is the only way the worker looks across tenants. It returns identifiers, not incident text.
- **Sessions:** the browser holds a random token and the database holds only its hash. Roles are read on every request, so removing one works immediately.
- **CSRF:** changes need a token that another website cannot read, plus the right `Origin`.
- **`Idempotency-Key`:** a double click creates one incident.

## A bug found by testing

After signing out, the previous person's incident list stayed on screen. Clearing the browser cache had disconnected the page from the session it was watching. The browser test caught it, and a component test now covers it.

## Limits

- Accounts are local: no password reset, email check, multi-factor or single sign-on.
- Sign-in limits by network address count everyone on this computer together, because Docker hides the real address.
- The API writes audit events but has no screen for them. A database administrator could still change them.
- A step that finished but was not saved before a crash runs again. Steps with outside effects will need their own duplicate protection.

## Interview questions

**Why is a lease not enough without a fencing token?**
A paused worker can wake up after its lease expired and still believe it owns the job. The token lets the database tell the old owner from the new one.

**Why return 404 instead of 403 for another tenant's incident?**
A 403 would confirm that the incident exists.
