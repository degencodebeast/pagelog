# Fixtures for ticket 05a

All bodies come from text saved in the full-loop report and the connector probe notes.
No new live call made them. Run, dataset and connection ids are replaced with placeholders.

- `refusal_bodies.json`: the three 403 texts of spec 5.2, as saved.
- `apify_run_ok.json`, `apify_item_ok.json`: a SUCCEEDED page fetch (fields as the report lists them).
- `apify_item_302.json`: the empty 302 run (status 302, 0 chars) that gives UNKNOWN.
- `gateway_list.json`: the connector list shape, one connection per provider, placeholder ids.
- `npm_record.synthetic.json`: synthetic, labelled. Hand-written to the shape of a registry record;
  it is not a real registry body. The real raw record is saved live by the release ticket.
