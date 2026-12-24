# Personal gateway not-dispatched attestation v1

Status: candidate, shipped in `guduu-personal-protocol` 0.3.0 (`receipt_evidence.py`).
Built by `scripts/build_personal_protocol.py`; Cloud consumes the wheel by SHA-256.

## Problem

The node marks a metered call dispatched before it POSTs to the personal gateway.
A gateway rejection that happened before any provider request (stale credential,
duplicate request id, output bound above the limit, stale catalog revision) used
to leave the node's hold `unknown` forever. Free accounts lock out after two.

## Wire format

On a 4xx/5xx JSON error from `/api/personal-dialogue/v1/chat/completions` (direct
or the stream `result` event), the gateway MAY add:

```json
"not_dispatched": {
  "attestation": {"version": 1, "audience": "guduu-personal-platform",
    "attestation": "gateway_not_dispatched", "actor": "<64 hex>", "id": "<32 hex>",
    "credential_sha256": "<sha256 of the exact bearer credential>",
    "http_status": 409, "issued": 1790000000},
  "signature": "<hex>"
}
```

`signature` is `receipt_evidence.signature(key, 'not_dispatched', attestation)`:
the existing host/gateway secret, domain-separated (`guduu-personal-receipt-v1:not_dispatched`),
exactly like receipt observations. No new key is introduced.

## Gateway rules

- Emit only when no provider request has been started for this HTTP request. The
  gateway sets a per-request flag immediately before every provider transport call;
  once set, no attestation is ever produced, whatever happens next.
- Emit only for a bearer credential whose signature verifies with the gateway key
  (legacy HMAC or `r1` dispatch token). Freshness is not required, so an expired
  but genuine credential can still be attested. Other callers receive nothing.
- The credential's request id must never have reached a provider through any copy
  of the request. Either this HTTP request holds the id's reservation row, or no row
  exists and the gateway atomically inserts a tombstone row (day `not-dispatched`,
  not counted towards the daily cap). A resent or concurrent copy of the same
  credential is then refused at reservation and is never attested. Without this, a
  rejected resend could release the hold of an earlier copy that was dispatched.

## Node rules

- Release the hold (`not_dispatched=True`, no usage) only when the response status is
  4xx/5xx, the envelope verifies with the node's key, `credential_sha256`, `actor`
  and `id` match the credential the node itself sent, `http_status` equals the
  response status and `issued` is within 600 seconds.
- Any other response, including old gateways, invalid or mismatched envelopes and
  transport failures, keeps the call `unknown` for reconciliation. Never retry.
- A 2xx response is never released.

The attestation states only that this gateway did not forward this request. It is
not a payment receipt and does not describe any other request with the same id.
