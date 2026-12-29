---
id: payments-provider-errors
title: Card provider errors
version: 1
owner: payments-platform
service: payments-api
environment: production
effective_from: 2025-03-01T00:00:00Z
---
# Card provider errors

## Symptoms

The card provider answers with `PROVIDER_DECLINED` or `PROVIDER_UNAVAILABLE`.

## Response

1. Check the status page of the provider.
2. A decline is an answer from the bank of the customer. Do not retry it.
3. If the provider is unavailable, turn on the second provider for new payments.
