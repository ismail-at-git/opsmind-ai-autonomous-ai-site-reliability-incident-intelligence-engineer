---
id: release-rollback
title: Roll back a release
version: 1
owner: platform
environment: production
effective_from: 2025-01-10T00:00:00Z
---
# Roll back a release

## When to use this

Use a rollback when the new revision fails and the old revision, under the same traffic, does not.
A release that happened close to the start of an incident is a reason to compare revisions. It is
not enough on its own.

## Before you start

- Confirm that the release did not change the database in a way the old revision cannot read.
- Find the last revision that was healthy.
- Get approval from someone who did not propose the rollback.

## Steps

1. Roll back one instance and leave the others unchanged.
2. Compare its error rate with the others for five minutes.
3. Roll back the remaining instances in groups.
4. Record the result in the incident, even if it did not help.
