# Numbered Marketplace releases

Use `major.minor.patch`, for example **0.4.0**. Increment the patch for fixes (0.4.1), the minor for new features (0.5.0), and the major for incompatible changes. A pre-1.0 version retains the project's early-development status.

For every release:

1. Update `custom_components/irrigation_garden/manifest.json` and `const.py` to the same version. Update the changelog, README files and installation guide.
2. If engine or dashboard sources changed, rebuild both language dashboards and `bundle.zip` with the existing build tools.
3. Open a pull request and wait for every validation job to pass, including the current stable HA version. Merge it into `main`.
4. Publish a GitHub Release with a tag matching the version, pinned to the tested merge commit. Mark regular releases as Latest. Use Pre-release only for beta versions.
5. Confirm the release tag's manifest and installer version agree and the release contains the tested payload. Keep older tags/releases for rollback.

Marketplace uses published GitHub Releases, not a manually added `version` field in `hacs.json`. A tag alone is insufficient. Users selecting `main` continue to follow commits; selecting the numbered release follows releases. Repository data refresh and download may be needed before the installed version changes.

## Polski

Poprawki: **0.4.1**, **0.4.2**. Nowe funkcje: **0.5.0**. Zmiany niezgodne: zwiększenie pierwszej liczby. Numer musi być identyczny w tagu, manifeście i `const.py`. Najpierw testy i scalenie, potem publikacja GitHub Release. W Marketplace wybierz numerowane wydanie zamiast `main`; samo utworzenie tagu nie wystarczy.
