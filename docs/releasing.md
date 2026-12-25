# Publishing a version

## Once, before the first version

1. **Name the repository `worksthere`**, under Settings → General. The links in the README, the
   website and the installers use that name. GitHub forwards the old address.
2. **PyPI.** On <https://pypi.org/manage/account/publishing/>, add a pending publisher:

   | Field | Value |
   | --- | --- |
   | PyPI project name | `worksthere` |
   | Owner | `satyamshrivastav955-dotcom` |
   | Repository name | `worksthere` |
   | Workflow name | `release.yml` |
   | Environment name | `pypi` |

   Do the same on <https://test.pypi.org/manage/account/publishing/>, with the environment
   `testpypi`. TestPyPI has accounts of its own. No password or token is stored anywhere.
3. **Environments.** Under Settings → Environments, create `pypi` and `testpypi`. If you add
   yourself as a reviewer of `pypi`, every version waits for your click.
4. **Website.** Under Settings → Pages, choose GitHub Actions as the source.
5. **Reports about security.** Under Settings → Code security, turn on private vulnerability
   reporting. [SECURITY.md](../SECURITY.md) sends people there.

## Every version

1. Set the version in `src/worksthere/_version.py` and describe it in `CHANGELOG.md` under
   `## 1.2.3`. The release stops if the tag, the version and the list of changes do not agree.
2. Merge it to `main`, and wait until everything is green.
3. Tag it:

   ```sh
   git switch main && git pull
   git tag v1.2.3 && git push origin v1.2.3
   ```

[release.yml](../.github/workflows/release.yml) builds the package and the programs for five
systems and tries each of them. Then it uploads to TestPyPI, installs from there, uploads to PyPI,
and makes the GitHub release with checksums, the Homebrew formula and the Scoop manifest. Last, it
moves the tag `v1`, which users of the action follow.

A version such as `1.1.0rc1` goes the same way, but is marked as a preview, and `v1` stays where
it is. A version on PyPI can never be uploaded a second time, so mistakes need a new number.

## The Marketplace

After the first release, open it on GitHub, choose Edit, and tick "Publish this Action to the
GitHub Marketplace". GitHub asks you to accept its terms the first time.
