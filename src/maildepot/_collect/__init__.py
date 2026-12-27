"""Copy or move the mail files found to one place. Start with `collect`.

- `collect`: `collect_files` decides what to take, and takes it
- `collector`: puts files into one directory, each under a name that is free
- `parts`: the files that make up one mail file and belong together
- `unpack`: only the mail files out of an archive
- `transfer`: copies or moves one file, never over another one
- `manifest`: `mail-files.csv`, the list of where each file came from
"""
