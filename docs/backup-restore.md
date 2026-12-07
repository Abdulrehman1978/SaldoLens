# SaldoLens backup and restore

## Create a backup

While SaldoLens is running, choose **Backup herunterladen** in the dashboard
sidebar. Save `saldolens-pruefbestand.sqlite3` in a private local folder. The
download uses SQLite's backup API to take a consistent snapshot, including
committed changes still in the write-ahead log (`-wal`). Copying the main file
while SaldoLens is running can miss those changes. If the app cannot start,
look for an existing download or an automatic or migration backup under
`.finance-review/backups/`.

## Verify a backup by restoring it to a separate file

1. Press `Ctrl+C` in the PowerShell window running SaldoLens and wait for the
   prompt to return. Make sure all instances and any other programs using the
   ledger have stopped before you restore it.
2. In PowerShell 5.1, from the SaldoLens project folder, set `$backup` to the full
   path of the backup and `$restored` to a new file path in a fresh, private
   temporary folder outside the installation. The destination file must not
   exist. Run the following command with those two paths.

   ```powershell
   py -3.14 -B review_storage.py "$backup" "$restored"
   ```

3. The command checks that the source is a SaldoLens ledger, checks its
   integrity and schema compatibility, then creates and checks the copy. It
   prints the new path on success and refuses to overwrite an existing file.
   If it fails, keep the installed files in place and check the error before
   trying another backup or a fresh destination.

You can stop here if you only wanted to test the backup. The installed ledger
is still in place.

## Put the verified file into service

1. With SaldoLens still stopped, locate the installed ledger
   (`.finance-review/review.sqlite3` in the project folder). Move the existing
   `review.sqlite3` and any `review.sqlite3-wal` and `review.sqlite3-shm` files
   together into a new, empty private archive folder. Keep their original
   names so you can put the set back if needed.
2. Check that all three original paths are clear. If an archive move fails,
   keep the app stopped until the original files are back together or all
   moves have completed. Place only the verified database at the now-empty
   `review.sqlite3` path. The archived sidecars belong with the archived
   database.
3. Start SaldoLens normally and check that **Buchungen** shows the expected
   data. Keep the original set until you are satisfied with the restore.
   If you need to roll back, stop the app again, move the restored database
   and any new sidecars to a separate folder, and put the original set back.

Use `--init` only for first-time setup. If the ledger is missing in an existing
installation, `--init` can create an empty ledger where you expect restored data.

## Practice with a disposable ledger

Run this in Windows PowerShell 5.1 from the project folder. It creates one
fictional booking in a new temporary folder, then uses the same SQLite copy
routine as **Backup herunterladen**. The example runs without starting SaldoLens.

```powershell
$demo = Join-Path ([IO.Path]::GetTempPath()) ('saldolens-demo-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $demo -ErrorAction Stop | Out-Null
$backup = Join-Path $demo 'backup.sqlite3'
$restored = Join-Path $demo 'restored.sqlite3'

@'
import sys
from pathlib import Path

from review_app import bootstrap
from review_storage import copy_verified

folder = Path(sys.argv[1])
csv = (
    "Girokonto;DE00000000000000000001\n"
    "Zeitraum:;01.01.2025 - 31.01.2025\n"
    "Buchungsdatum;Wertstellung;Status;Zahlungspflichtige*r;Zahlungsempf\u00e4nger*in;"
    "Verwendungszweck;Umsatztyp;IBAN;Betrag (\u20ac);Gl\u00e4ubiger-ID;Mandatsreferenz;Kundenreferenz\n"
    "02.01.2025;03.01.2025;Gebucht;Musterkonto;Musterladen;Testbuchung;\u00dcberweisung;;-12,34;;;\n"
)
(folder / "demo.csv").write_text(csv, encoding="utf-8")
ledger = folder / "demo.sqlite3"
bootstrap(ledger, folder)
copy_verified(ledger, folder / "backup.sqlite3")
'@ | py -3.14 -B - "$demo"
if ($LASTEXITCODE -ne 0) { throw 'Creating the synthetic backup failed.' }

py -3.14 -B review_storage.py "$backup" "$restored"
if ($LASTEXITCODE -ne 0) { throw 'Restoring the synthetic backup failed.' }

@'
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

path = Path(sys.argv[1]).resolve()
with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
    bookings = db.execute("SELECT day, cents, party FROM bookings").fetchall()
if bookings != [("2025-01-02", -1234, "Musterladen")]:
    raise SystemExit("The restored ledger does not contain the expected test booking.")
print("Restored one booking for -12.34 EUR at Musterladen.")
'@ | py -3.14 -B - "$restored"
if ($LASTEXITCODE -ne 0) { throw 'Checking the restored booking failed.' }
```

The example ends with a verified temporary file. After practicing, delete the
demo folder shown in the restore output.
