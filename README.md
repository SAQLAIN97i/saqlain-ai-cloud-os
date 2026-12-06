# Saqlain AI Cloud OS

A modular, multi-agent AI workspace designed for Telegram-first access.

## Project direction

- **Primary orchestrator:** Hermes Agent (planned; integration subject to runtime compatibility)
- **Specialist agents:** coding, research, browser, file and video workflows
- **Shared services:** task coordination, memory, files and tool adapters
- **User interface:** custom responsive web workspace
- **Remote control:** Telegram bot
- **Deployment target:** Telegram Serverless when access is granted and its runtime limits are verified

## Architecture principles

1. Keep the orchestrator and specialist agents loosely coupled.
2. Connect tools through documented interfaces such as MCP, ACP or explicit APIs where supported.
3. Do not assume every agent supports every protocol; use adapters where needed.
4. Keep secrets out of Git. Never commit bot tokens, API keys or passwords.
5. Treat terminal execution and browser automation as privileged capabilities.
6. Make backend and compute requirements explicit; GitHub stores source code but does not provide a persistent agent runtime.

## Planned milestones

- [ ] Define interfaces and deployment constraints
- [ ] Build responsive workspace UI
- [ ] Implement agent orchestration adapter
- [ ] Add task and approval management
- [ ] Add persistent memory and file storage
- [ ] Add browser and coding tools
- [ ] Add video workflow integration
- [ ] Connect Telegram bot
- [ ] Evaluate Telegram Serverless deployment compatibility

## Current status

Project scaffold only. No agents, cloud execution, memory store or video rendering service are connected yet.
