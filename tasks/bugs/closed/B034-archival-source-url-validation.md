B034: The photo editor saves unusable archival source URLs
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/72
Found: 2026-12-16, M1.032

Occurrences:
- 2026-12-16, M1.032. Add a new archival source on a draft. Enter `https://example.org:archive/1902`, `https://example.org:65536/1902` or a host containing a space, then save.

Error Lines:
- The source validator returned no errors for all three cases. Parsing the port raises `ValueError` for the first two.

Evidence before the fix:
- `app/templates/admin/photo_edit.html:10,58` disables native validation on the form.
- `app/admin/photo_form.py:160-171` checks only scheme and hostname presence. `app/admin/photo_edit.py:181-193` stores the supplied URL.

Known:
- Verified the form validator directly. A syntactically broken reference can become part of an archival record even though the field promises a full web address.

Outcome:
- The editor checks the syntax of new HTTP and HTTPS source URLs without contacting the site. The URL stays optional. Internationalized hostnames, IPv4 and bracketed IPv6 are supported.
- All three reported inputs now return an inline error and keep the submitted value for correction. Integration tests verify that no source is created or linked and that a valid URL keeps its port, path, query and fragment.
- Existing archival records are unchanged.
