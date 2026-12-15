# py backup.py  -> saves a dated copy of the database in the backups folder
import sqlite3, os, datetime
here=os.path.dirname(os.path.abspath(__file__)); os.makedirs(os.path.join(here,"backups"),exist_ok=True)
src=sqlite3.connect(os.environ.get("SQLITE_PATH",os.path.join(here,"business.db")))
dst=sqlite3.connect(os.path.join(here,"backups",f"business-{datetime.datetime.now():%Y%m%d-%H%M%S}.db"))
src.backup(dst); dst.close(); src.close(); print("Backup OK")
