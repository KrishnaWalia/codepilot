# Security Policy

## Supported version

Security fixes are applied to the latest release.

## Reporting a vulnerability

Do not publish exploitable details in a public issue. Contact the repository maintainer privately using the security contact configured on the GitHub repository.

## Security boundaries

CodePilot is an AI agent that can inspect files and, with user approval, execute commands. It is not a security sandbox.

- Use least-privilege OS accounts.
- Prefer a disposable Git clone or container for untrusted projects.
- Review every command before approving it.
- Do not expose secrets or proprietary code to hosted inference unless authorized.
- Keep dependencies updated.
- Never commit tokens, `.env` files, local databases or conversation logs.

## Known limitations

Workspace path validation protects CodePilot's own file tools. It cannot constrain arbitrary side effects of a shell command after the user approves it. Prompt-injection defenses are best-effort; model output and repository content remain untrusted.
