"""Find the emails online that are safe in the mail home, and move them to the trash
there. Start with `plan`.

- `plan`: `plan_free_space` decides which emails are safe, and why others stay
- `report`: the plan, as the command line and `MailHome.free_space` give it
- `copies`: read the mail home, and see which emails it really holds
- `lists`: write the plan as a CSV file to edit, and read it again
- `trash`: `move_to_trash` checks each email once more, then moves it
"""
