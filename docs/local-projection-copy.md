# Use a private local copy of the master forecast

The publisher can use a local canonical edition without making an editorial model
or xPts URL request. Before running the publisher, an authorized private refresh
process must place these exact files from one validated MY-FPL-DATA edition in a
private directory (for example in the runner's temporary directory):

- current-predictions.json.gz
- receipt.json

Set FPL_LOCAL_FORECAST_DIR to that directory. Do not add the files to Git, a
public Actions artifact, a public cache, a job summary or a log. A separately
provisioned private cache or runner is required for reuse across GitHub-hosted
runs. This repository does not currently provision storage or copy credentials.
The configured directory must come from a trusted private staging process; a
checksum pairs the files and detects corruption, not an untrusted publisher.

The copy keeps the original model, values, generation time, scope and provenance.
It must match the current official gameweek, season, deadline and fixture IDs.
The reader does not use an edition older than 12 hours or a prior gameweek.
It does not invent EO, player numbers, or fixture data. Fixture Watch, Value
Board and consumers of fixture xPts can use these locally verified values.
An invalid local copy does not silently try an alternative remote forecast.
Existing no-projection fallbacks stay available and are labeled separately.
Without the local directory configuration, existing reviewed URLs and fallback
behavior are unchanged. Live official observations are still required.
