---
id: client-disconnects
title: Clients that disconnect early
version: 1
owner: platform
effective_from: 2025-04-01T00:00:00Z
---
# Clients that disconnect early

`CLIENT_DISCONNECT` means that the caller closed the connection before the answer was ready. A few
per hour are normal, for example when someone closes a browser tab.

Investigate only when the number rises clearly above its usual level. It is then often a result of
slow answers, not their cause.
