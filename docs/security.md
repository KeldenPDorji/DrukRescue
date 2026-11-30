# Security

Who might attack DrukRescue, what stops them, and what we knowingly leave open. Evidence: [test report](test-report.md).

## Threat model

| Attacker | Wants to | Stopped by |
|---|---|---|
| Anonymous internet user | use the API without an account | gateway rejects requests without a valid JWT (only register and login are public) |
| Password guesser | take over an account | 10 logins/min per IP at the gateway; account locked 15 min after 5 wrong passwords, also for guesses from many IPs at once; scrypt hashes |
| Account hunter | learn which emails have accounts | unknown emails get the same answers and the same lockout, and take the same time |
| Citizen | act as admin or responder | roles checked at the gateway **and** in each service; registration always creates a citizen |
| Citizen | forge identity headers | gateway strips `X-User-*` and sets them itself from the JWT |
| Holder of a stolen session | take over the account for good | changing the password needs the old one, and those guesses are limited too |
| Compromised pod | reach other services or the databases | default-deny NetworkPolicy; each service lists who may call it |
| Compromised service | read another service's data | one database user per service, with rights on its own schema only |
| Insider | change history unnoticed | append-only audit log, hash-chained, checked by `GET /audit/verify` |
| Flooder | exhaust the system | per-user and per-IP rate limits, 1 MB body limit |
| Supply chain | ship a malicious or vulnerable image | CI actions pinned to commits, scanner pinned by digest and run without credentials, build fails on fixable CRITICALs |
| Anyone with the repository | find secrets | none in Git; generated per cluster by `scripts/create-secrets.sh` |

Containers run as non-root with a read-only file system, no capabilities and the RuntimeDefault seccomp profile.

## Rotating the JWT secret

Logs everyone out. Tested: the old token gets 401 afterwards, a new login works.

```bash
kubectl -n drukrescue create secret generic drukrescue-jwt --from-literal=secret="$(openssl rand -hex 32)" \
  --dry-run=client -o yaml | kubectl apply -f -
kubectl -n drukrescue rollout restart deploy/auth deploy/gateway
```

## Known limits

- **JWTs can't be revoked.** They last 8 hours; changing a password doesn't end existing sessions. Rotating the secret does.
- **Lockout can be abused** to lock somebody out for 15 minutes. We accept that in exchange for stopping distributed guessing.
- **Rate limiting fails open** if Redis is down: in a disaster, availability matters more.
- **Pods in `drukrescue` can open connections to the data layer** (they still need a password). Per-service rules are the next step.
- **Labels are identity.** Whoever may create pods in `drukrescue` can label one as the gateway, so that right must stay restricted.
- **No TLS yet.** The demo runs on one laptop; a deployment would terminate TLS at the ingress.
- **The hash chain proves changes, it doesn't prevent them**, and somebody who can rewrite the whole table can rebuild it.
