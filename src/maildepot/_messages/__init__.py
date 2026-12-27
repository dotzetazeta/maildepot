"""One email, wherever it comes from. Start with `text`.

- `text`: decode the body, the headers and the names of attachments
- `headers`: date, sender and folder of an email; is it unread or deleted
- `duplicates`: tell whether two emails are the same
- `folder_names`: `Sent` for `Gesendete Elemente`, Gmail labels, folders of a tree
- `folder_translations`: what these folders and labels are called in each language
- `mbox`, `emlx`: the files of Thunderbird and Apple Mail, email by email
- `apple_parts`: put attachments back that Apple Mail keeps in other files
"""
