# Interview guide

Say these in your own words. If you cannot explain one, read the linked note first.

## In one minute

"OpsMind investigates service incidents. It gathers logs, metrics and changes, lets an AI compare possible causes, and checks every quote and number with code. If one safe fix is known, a second person approves it, and the app measures whether it helped. It runs on synthetic data. The hard part was not calling the AI. It was making sure that a wrong answer or a crash cannot do damage."

Be open about how you built it. If you used an AI assistant, say so, and explain which decisions you understand and would defend.

## Questions to expect

**Why not let the AI agent decide everything?**
Its cost and its end would be unpredictable, and hidden text in a log could steer it. Here the model answers questions and code chooses the next step. ([note 5](learning/05-investigation-graph.md))

**How do you stop hallucinations?**
You cannot stop them, but you can catch many. Each claim names one piece of evidence and copies a quote. Code looks for both. It cannot catch a wrong conclusion from true quotes, so confidence has rules and a person decides.

**What happens if the worker crashes?**
Its lease expires and another worker continues from the last saved step. A fencing token stops the old one from writing. Effects have unique keys, so a repeated step changes nothing. ([note 2](learning/02-identity-and-queue.md))

**Why PostgreSQL for the queue and the vectors?**
One database keeps the incident, the job and the event in one transaction. At this size a separate queue or vector store would add work and no benefit.

**How are tenants kept apart?**
By row-level security in the database. If a query forgets the filter, it finds nothing.

**Why hybrid search?**
Embeddings find similar meaning but can miss an exact error code. Word search finds the code but not a rephrased question. Their rankings are combined. ([note 4](learning/04-retrieval-and-models.md))

**What is MCP doing here?**
The evidence tools run in a separate process with a read-only database login and access to one dataset. The worker's keys do not reach it. ([note 3](learning/03-simulation-and-mcp.md))

**How do you know it works?**
Tests with scripted answers cover the rules, crashes and approvals. Live runs with Gemini show how it does with a real model. I also measured the accuracy on incidents that were written before each version ran, and I publish the mistakes. The numbers are small, so I always say how many runs they come from.

**What would you do next?**
Collect real, anonymous incidents with known causes, measure the accuracy, and then connect one read-only source.

## Weak points, and good answers

| Weak point | Answer |
|---|---|
| Only synthetic incidents | "Thirty with known causes. Good for finding mistakes, but they do not prove how it does on real ones." |
| One kind of action, and simulated | "I wanted the approval to be right before adding more." |
| No traces or dashboards | "Runs record their timing, and logs are structured. Tracing comes next." |
| The free AI plan is slow and limited | "The provider can be changed in the settings, and limits are reported." |
