# Fixtures for the page-loop integration tests (ticket 15, offline part)

- `js_page_static.synthetic.md`: SYNTHETIC. What a plain fetch of a JavaScript-priced page
  returns: the price cell holds `$-` (the script has not run).
- `js_page_rendered.synthetic.md`: SYNTHETIC. The same page after the script ran: `$0.40`.
  Both are made up for the test; they copy the shape of the Azure case, not its text.
