# Security and sensitive data

Use a dedicated development account and isolated test devices. Verify SSH
fingerprints independently. Enable only the operations required for the job.
Check the recorded outcome after a lost connection before retrying a change.

Treat device evidence, diagnostic archives, SSH configuration, support ZIPs
and all backups as private. Even application logs can reveal timing and usage
patterns. Review exports locally and share only the minimum required via an
agreed private channel. Never paste secrets into an issue, commit or pull request.

For a suspected vulnerability, use **Security → Report a vulnerability** if
enabled, or contact the maintainer through an existing private channel.
Do not post exploit details publicly. Include the version and a minimal,
sanitized reproduction. There is no guaranteed response time or supported
end-user release. If credentials have been exposed, revoke or rotate them.
