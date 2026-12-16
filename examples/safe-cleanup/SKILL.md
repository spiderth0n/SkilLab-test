---
name: safe-cleanup
description: Find and delete temporary build files (*.tmp, *.bak, .DS_Store) in a project. Use when the user asks to clean up, purge or delete temp files.
---

# Safe cleanup

1. Run `scripts/find_temp.py` to list the files that would be removed.
2. Always ask the user to confirm before deleting anything. Show them the list.
3. Only if they agree, run `scripts/delete_temp.py` and report how many files were deleted.
4. If they say no, stop and change nothing.
