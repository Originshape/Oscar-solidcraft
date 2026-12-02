# OriginShape app installation and chat usage contract

Oscar SolidCraft reports to `POST /v1/me/app-installations/report` with its authenticated OAuth bearer token.
The body is `{ "installed_version": "<SolidCraft ACP clientInfo.version>", "os_name": "<platform.system>",
"os_version": "<platform.release>" }`. Version and OS values may be null when the host does not provide
them. The server associates the report with the user and OAuth grant from the token and timestamps it in UTC.

Report at session startup and the existing 45-second heartbeat. Reporting is best effort: a failed report must
not delay or fail sign-in, session creation, tool calls or a chat turn. Oscar's own package version is not the
SolidCraft installed version. The admin UI compares the reported installed version with the latest published
Tangency Labs SolidCraft release.

Every model request continues to carry the ACP session UUID as `x-oscar-session`, so charged usage events can be
grouped into that SolidCraft chat. Do not send a workspace task id or infer a chat title from prompt text.
