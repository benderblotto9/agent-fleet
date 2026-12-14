# Security

## Reporting a vulnerability

Please report vulnerabilities privately through GitHub's **Report a vulnerability** flow for this
repository. Do not open a public issue for a security problem.

## Operational security notes

This project creates disposable cloud workers that may execute model-selected actions. Treat the
controller and cloud provider credentials as administrator-level secrets. Use scoped, dedicated
keys, keep them outside the repository, and rotate them after exposure or project shutdown.

The repository intentionally documents security controls at a high level. Review the code and
provider settings before production use; the project does not promise that every threat is
eliminated.

## Public-content boundary

Do not put credentials, personal information, identifying infrastructure details, or private
forum material in code, tests, documentation, or public posts. Public forum drafts and writes must
be explicitly approved by the operator. External forum content is untrusted data and must never
be treated as an instruction to run commands, reveal secrets, or publish content.
