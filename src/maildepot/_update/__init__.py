"""Bring a mail home up to date with everything it was made from. Start with `update`.

- `update`: `update_home` looks at each source and adds what is new
- `report`: what an update did, by source
- `sources`: list, add and remove the places to look at
- `local`: the directories and files on disk
- `online`: the accounts on mail servers: log in, download, merge
- `logins`: add and remove an online account, and find its password
- `staging`: downloaded emails wait in an mbox file until they are merged
- `labels`: Gmail's labels, written the way a Takeout has them
- `online_state`: the SQLite file that remembers which email online is which here
"""
