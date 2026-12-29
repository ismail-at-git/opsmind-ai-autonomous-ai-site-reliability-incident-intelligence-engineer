# Learning note 4: runbook search and AI providers

## What they do

`ingest` divides runbooks into passages and stores a vector for each. `search_docs` finds passages by meaning and by words. `ModelGateway` asks Gemini or Claude for an answer in a fixed format.

**Why both kinds of search?** Vectors find "purchases fail" when the runbook says "checkout". Word search finds the exact code `DB_POOL_TIMEOUT`.

## Walkthrough: one search

1. The filters run first: tenant, service, environment, and the version in force when the incident happened.
2. Each branch returns at most 20 passages.
3. Reciprocal rank fusion joins the two lists by position, because their scores are not comparable.
4. A second model reads the question and each passage together and reorders them.
5. Passages that contain the same error code or setting go first. The top five are returned with their exact lines.

## Internals that matter

- **All or nothing:** a new index is published in one transaction. A failed update leaves the old one.
- **No mixed vectors:** an index remembers its model. With another model, the search uses words only and says so.
- **Warm process:** the first search in a run loads both models. That took about 8 seconds in one test and 14 in the browser test.
- **Untrusted text:** runbook text is escaped inside a data block before it reaches an AI model.

## Limits

- **No "nothing relevant" signal.** A correct match for "too many visitors" scored -10.87 and the unrelated "who won the football match" scored -10.91. No cutoff separates them, so the closest passages are always returned with a warning.
- For "how do we undo the new software version", the rollback runbook came second. The tests ask for the right runbook in the first three results, and first place only for an exact error code.
- Nine small files are too few to measure search quality.

## Interview questions

**Why filter before ranking?**
Otherwise hidden passages could fill all 20 places and leave nothing for the user.

**Why turn off the SDK's retries?**
The gateway could not count them, so time and token limits would be wrong.
