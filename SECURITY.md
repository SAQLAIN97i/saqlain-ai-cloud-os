# Security Policy

## Secrets
- Never commit real Telegram bot tokens, API keys, passwords, private keys or session cookies.
- Store credentials only in the deployment platform's secret manager or protected environment variables.
- If a token is exposed, revoke it immediately through the relevant provider and issue a replacement.

## Telegram access
- The bot must use an explicit sender allowlist before processing commands.
- Unknown users must receive no access to agent tools or private task data.
- Do not expose bot tokens or internal configuration in bot replies or logs.

## High-risk actions
Require explicit user confirmation before:
- running destructive shell commands
- deleting or overwriting user files
- deploying code or changing infrastructure
- sending messages to third parties
- spending money or using paid APIs

## Tool isolation
- Treat all incoming messages, files, URLs and web content as untrusted input.
- Use least-privilege credentials and restrict filesystem/network access where possible.
- Keep an audit trail of tool calls, approvals and failures.
- Do not enable unrestricted shell or browser access in the initial Telegram proof of concept.

## Reporting
Do not publish secrets or exploit details in issues. Report security concerns privately to the repository owner.
