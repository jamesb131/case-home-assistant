# Room temperature and humidity history

When `HOME_ASSISTANT_URL` and `HOME_ASSISTANT_TOKEN` are configured, CASE reads
current room sensor states and the last 24 hours of Home Assistant recorder
history. This uses the REST history API (the History/Recorder integrations must
record these entities). No MQTT polling windows are needed for room sensors.
The existing MQTT/database path remains available when HA is not configured;
last stored readings are a fallback when HA reads fail.

Room names and Zigbee device names still come from `zigbee_environment_devices`.
By default, CASE matches exact entity names such as
`sensor.jc_bedroom_temp_sensor_temperature` and
`sensor.jc_bedroom_temp_sensor_humidity`, or equivalent friendly names. It does
not guess between ambiguous matches. For renamed entities, configure the optional
`home_assistant_environment_entities` CASE Core setting (the environment variable
is `HOME_ASSISTANT_ENVIRONMENT_ENTITIES`):

```json
{"James & Chris":{"temperature":"sensor.bedroom_temperature","humidity":"sensor.bedroom_humidity","battery":"sensor.bedroom_battery"}}
```

Values are entity IDs. Optional metric keys are `temperature`, `humidity`,
`battery`, and `linkquality`. Automatic matching still applies to omitted keys.

Room cards show temperature to one decimal place and a larger blue temperature
chart with temperature and time axes. Select a graph to open a larger view with
separate temperature and humidity graphs and values on touch or hover. All
recorded changes are retained on a shared 24-hour time axis; each metric has its
own vertical scale. Unknown/unavailable states break the relevant line; missing samples are
not invented. Current readings retain HA's report timestamps. History requests
refresh each minute and preserve the previous chart if a request fails.

Verification after deployment: compare the bedroom's current temperature and
humidity, last report time, and 24-hour rises/dips against HA. On a sensor with
many recorded changes, CASE should show those changes rather than 24 averages.
