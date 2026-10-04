# Releases and branch governance

## Release profile

A release publishes one exact `main` commit. The **Release** workflow
(`release.yml`, manual dispatch with a `version` input) builds and qualifies the
packages with `nox -s package` and then runs `nox -s release`, which refuses
unless:

- push CI succeeded on that exact commit;
- the version equals `project.version` in `pyproject.toml`;
- exactly one wheel and one sdist were built.

It then creates the `v<version>` release on that commit with these assets:

| Asset | Content |
| --- | --- |
| wheel and sdist | The packages qualified by `nox -s package`. |
| `sbom.cdx.json` | CycloneDX SBOM of the frozen set of every pinned dependency group. |
| `release-provenance.json` | Source SHA; matrix path, SHA-256, schema version, row count and states; `pyproject.toml` SHA-256 and the frozen dependency set; package digests and sizes; SBOM digest; the CI run; retained qualification evidence; the OCI disposition. |
| `SHA256SUMS` | Checksums of every asset above. |

The profile requires source CI only. Qualification evidence is recorded rather
than required:

- the provenance lists every controller, software or physical
  qualification-mode artifact named for the source SHA;
- the release notes name the layers with retained evidence.

A release claims no qualification layer beyond that record and the matrix
states it captures. GitHub artifact attestations are not available for private
personally owned repositories, so the checksummed provenance manifest is the
attestation. SynthRAN publishes no OCI image (see [security.md](security.md)).

## Branch ruleset for `main`

Rulesets are available on GitHub Pro. The repository owner applies one branch
ruleset targeting `main` under **Settings → Rules → Rulesets** with:

| Rule | Setting |
| --- | --- |
| Require a pull request before merging | On. Required approvals: 0, so a single maintainer can merge their own reviewed PR. |
| Require status checks to pass | `Required` (the CI aggregate) and `Audit / Dependencies and secrets` (the Security audit). Require branches to be up to date before merging. |
| Block force pushes | On. |
| Restrict deletions | On. |
| Bypass list | Repository admin, **for pull requests only**. This is the controlled emergency path; a bypass merge still goes through a PR that records why. |

CodeQL and Scorecard run on `main` after merge rather than on pull requests, so
they are not required status checks.
