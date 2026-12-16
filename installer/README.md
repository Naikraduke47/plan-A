# Windows test installer

Use the project virtual environment and pass `--test` to run the offline suite against a temporary extraction of the exact payload before compilation.

On Windows x64 with Python 3.14 and the .NET Framework 4.x compiler, run `py -3.14 -B installer/build.py` from the repository root. The file list is explicit. Add new required modules and offline tests to it. The build verifies the ZIP and runs `dist\NONG-ZUUS-Setup.exe --verify`, which reads the package without starting setup.

Each installation extracts to a fresh per-user version directory. The virtual environment, local account configuration and receiver journal are shared across upgrades. This build has no automatic rollback. Test initial installation and upgrades on disposable Windows profiles before distribution. Confirm the stop state, separate user credentials, form previews, record-only TEST, account switching and an authorized demo run including duplicate alerts and broker rejections.

Sign the final binary before public distribution. The app looks for a stable GitHub Release tagged vX.Y.Z with asset NONG-ZUUS-Setup.exe and the corresponding SHA-256 digest. The build does not publish a release or install anything.
