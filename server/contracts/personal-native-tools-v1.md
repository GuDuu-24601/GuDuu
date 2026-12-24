# Native tool calls behind the personal text protocol v1

Status: candidate. Nothing changes until an operator adds `native_tools` to the gateway configuration.
Example: `personal-native-tools-v1.json`. The gateway repository keeps an identical copy and both test suites use it.

## Why a translation

Main AI's lookups travel as text (`<guduu_action>`), so the local privacy review, the device review and the
request digest all see every tool name, argument and result. Providers are more reliable with native tool
calls. Sending native fields from the node would need a second path through every one of those checks.
Instead the node's request and response format stay exactly as they are, and only the gateway's hop to the
provider is native.

## Node to gateway

The tool section of the system message carries two tagged parts, once each, separated by one space:

- `<guduu_tool_specs version="1">[...]</guduu_tool_specs>`: JSON list of `name`, `description`, `arguments`
  (argument name to description; every argument is a string) and, when not empty, `required`. `<` is written as `<`.
- `<guduu_tool_format>...</guduu_tool_format>`: how to write a call as text. The gateway removes it for a native request.

Rules that hold for both forms stay outside the tags. Steps use the existing messages: an assistant message
with only `<guduu_action>` blocks, then a user message with one `<guduu_tool_result>` per call that ran.

## Gateway

- Acts only for a model on the operator's list: `"native_tools": {"enabled": true, "models": ["claude-opus-5-5"]}`.
  Web-search turns, audio requests and structured decisions keep the text form.
- Offers the listed tools, and replays each step that matches this contract exactly as native calls and
  results. Any part that does not match stays text. A missing, repeated or malformed tag means the whole
  request stays text.
- Writes native calls back as `<guduu_action>` blocks with finish reason `stop`, and drops prose beside them.
  A reply cut off inside a call is refused. Usage is settled from the provider receipt as before.
- Never runs a tool and never streams call arguments.

## What this does not grant

The tags carry no authority. The node still accepts only its registered read-only tools, validates every
argument and checks account scope itself. Text that imitates the tags can at most make a model name a tool
that the node then refuses. Writes keep their separate confirmation cards.

## Rollout and rollback

Either repository may be deployed first: an older gateway passes the tags on as labels, and a newer gateway
leaves untagged requests alone. Add one model at a time after a live check of a lookup, a parallel lookup
and a follow-up answer. Removing the model or the setting returns it to text at once.
