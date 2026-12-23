import os
import tempfile

# Loaded before any test module imports the app (config is cached on first use),
# so backups written by tests never land in the repo's data/backups.
os.environ.setdefault("MV_BACKUP_DIR", tempfile.mkdtemp(prefix="mv-backups-"))
