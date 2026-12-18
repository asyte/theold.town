B030: A long municipality name pushes the admin panel beyond a phone screen
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/68
Found: 2026-12-16, M1.021

Occurrences:
- 2026-12-16, M1.021. Make two municipalities available to the admin and name one `Municipality of the District of Chester, Nova Scotia`. Open Account at a 375 CSS pixel viewport.

Error Lines:
- Chromium reported a 409 px document width and a 393 px municipality selector. Short names kept the document at 375 px.

Evidence before the fix:
- `app/templates/admin/base.html:39-50` renders every name in the shared selector.
- `app/static/css/admin.css:29-49` allows wrapping around the select but does not constrain its width. `app/models/municipality.py` allows names up to 100 characters.

Known:
- Reproduced with the account HTML and shipped styles in Chromium. Constraining the navigation and selector to the available width eliminated the overflow. This occurs independently of the photo detail image fixed in B003.

Unknown:
- How other native select implementations size the same options.

Outcome:
- The admin navigation can shrink below the longest option's width. The municipality selector stays within the form and the controls wrap as needed.
- A Chromium regression test opens Account at 375 CSS pixels and checks for horizontal overflow with Dwight selected and again with the long Chester name selected.
