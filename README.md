# sifli-skills

SiFli agent skills for the existing [`skills`](https://www.npmjs.com/package/skills)
CLI.

## Usage

```sh
npx skills add OpenSiFli/SiFli-Skills --list
npx skills add OpenSiFli/SiFli-Skills --skill sftool -g -a codex -y
npx skills add OpenSiFli/SiFli-Skills --skill '*' -g -a codex -y
```

On Windows, `*` does not need quotes:

```powershell
npx skills add OpenSiFli/SiFli-Skills --skill * -g -a codex -y
```

With `skills@1.5.15`, `-g -a codex` installs to `~/.agents/skills`.

## OCR comments

Install the Gerrit review assistant with:

```sh
npx skills add OpenSiFli/SiFli-Skills --skill sifli-ocr-comments -g -a codex -y
```

On the company network, ask your agent to list comments on a Gerrit change.
The skill connects to the company OCR console automatically. On first use,
the agent can request a personal OCR token using your existing GitHub sign-in.
See the [skill instructions](skills/sifli-ocr-comments/SKILL.md) for details.

## Sync

Maintain `sifli-ocr-comments` directly in this repository. Update its
`metadata.version` in `SKILL.md` when releasing a new version. The sync script
uses `rsync` to preserve directories listed in `local_skills` and rejects
upstream skills with the same name.

This repository mirrors every first-level skill under `skills/` from the
configured upstream OpenSiFli repositories. Refresh it manually with:

```sh
bash scripts/sync-skills.sh
```

GitHub Actions also runs the same sync every 6 hours and commits changes when
upstream skills are added, removed, or changed.

## Available Skills

| Skill | Source |
| --- | --- |
| `musb-reg-dump-analyzer` | `OpenSiFli/SiFli-SDK` |
| `sf32lb57-add-part-number` | `OpenSiFli/SiFli-SDK` |
| `sifli-board-debug` | `OpenSiFli/SiFli-SDK` |
| `sifli-build-win` | `OpenSiFli/SiFli-SDK` |
| `sifli-code-review` | `OpenSiFli/SiFli-SDK` |
| `sifli-crash-dump-triage` | `OpenSiFli/SiFli-SDK` |
| `sftool` | `OpenSiFli/sftool` |
| `sifli-sdk-codekit` | `OpenSiFli/SiFli-SDK-CodeKit` |
| `sifli-ocr-comments` | `OpenSiFli/SiFli-Skills` |
