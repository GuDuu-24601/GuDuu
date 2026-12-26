# Conversations, channels and people

Features (availability from the registry; the live report decides readiness):

- `main_chat` (available): Main AI conversation.
- `chat_history` (available): Past conversations.
- `channels` (available): Channels.
- `direct_messages` (available): Direct messages.
- `friends` (available): Friends.
- `workspaces` (available): Workspaces.
- `ai_channels` (planned): AI channels.
- `attachments` (requires_user_selection): Attach files the user selects to a message.

Settings for app.set_preference (value must differ from the reported current value; a request without a value means the other value):

- `channel_limit`: 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20
- `direct_limit`: 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20

Actions: `app.open`, `app.set_preference`, `app.workspace_publish`, `app.channel_leave`, `app.channel_delete`, `app.external_start`, `app.external_block`

The live report lists the channels this account has joined. Leaving any listed channel, and deleting a personal channel this account created, each go through one confirmation card the user approves on the device every time. Workspace channels are managed by their workspace. On a self-hosted server that talks to other servers, the report also lists external conversations; starting one with a full ID on another server, or blocking its person, each go through a confirmation card. Only the server administrator changes which servers it talks to, in the setup page.
