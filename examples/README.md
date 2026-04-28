# Examples

`sample_raw/` is a snapshot of what the centralized RAW vault looks like
on disk after a `socialvault ingest --provider github_stars` run. The
MCP server reads this exact layout — there is no separate "processed"
or "knowledge" layer in this version.

To recreate live:

```bash
SOCIALVAULT_OFFLINE=1 VAULT_ROOT=./.vault \
  socialvault ingest --provider demo --user gokul
ls -R .vault/vault/gokul/
```
