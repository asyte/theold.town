# Common passwords

`common-passwords.txt.gz` is the list the password policy (`app/auth/password_policy.py`) refuses: one password per line, case-folded (lowercase), sorted, UTF-8, gzipped. It holds only entries of 12 to 128 characters, since anything shorter or longer is refused anyway. That leaves 72,988 entries.

It is the union of three lists from [SecLists](https://github.com/danielmiessler/SecLists) (MIT License, copyright Daniel Miessler), in `Passwords/Common-Credentials/`:

- `Pwdb_top-1000000.txt`
- `xato-net-10-million-passwords-1000000.txt`
- `100k-most-used-passwords-NCSC.txt`

To rebuild it, download those three files into a folder and run this from that folder:

```python
import gzip
from pathlib import Path

names = [
    "Pwdb_top-1000000.txt",
    "xato-net-10-million-passwords-1000000.txt",
    "100k-most-used-passwords-NCSC.txt",
]
words = set()
for name in names:
    for line in Path(name).read_bytes().decode("utf-8", "ignore").splitlines():
        word = line.strip().casefold()
        if 12 <= len(word) <= 128:  # characters, not bytes
            words.add(word)
data = ("\n".join(sorted(words)) + "\n").encode("utf-8")
with open("common-passwords.txt.gz", "wb") as file:
    with gzip.GzipFile(fileobj=file, mode="wb", compresslevel=9, mtime=0, filename="") as gz:
        gz.write(data)
```
