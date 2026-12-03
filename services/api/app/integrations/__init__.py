"""Enterprise integrations (milestone 11).

* ``connectors``: external sources of machine readings (another MQTT broker, OPC UA servers,
  a labelled simulated source). They map data to ``TelemetryMessage`` and hand it to the
  existing ingest pipeline, so validation, de-duplication, machine state, alerts and
  analytics are the same as for the built-in MQTT path.
* ``weather``: outdoor conditions per site from a weather provider, stored as returned.
* ``manager``: starts, stops and monitors enabled integrations; persists their status.
* ``api_keys`` / ``public``: keys and REST endpoints for authorised external applications.
* ``webhooks``: signed event delivery with retries and a delivery log.
* ``csv_io``: validated CSV import of machines and sensors, and CSV exports.
"""
