# Conversational Control of a Service Oriented IoT Field

## API documentation

Every REST service documents its API with OpenAPI. There are two ways to read it:

- **Live Swagger:** while the stack is running (`docker compose up -d`), open the service's `/docs` link below. You can try the calls there: press **Authorize** and paste a token (see [Tokens](#tokens)).
- **Exported specs:** the files in [`docs/api/`](docs/api/) are the same documentation, exported from the code. You can read them without running anything. The MQTT interfaces are described with AsyncAPI, because Swagger only covers HTTP.

| Service | Layer | Live Swagger | Exported spec |
|---|---|---|---|
| dashboard | UI | none (Dash app; its MCP endpoint is `/_mcp`) | none |
| telegram_assistant | UI | none (no HTTP API: it reads Telegram through telegram_adapter) | none |
| irrigation_control | process-centric | http://localhost:5600/docs | [irrigation-control.yaml](docs/api/irrigation-control.yaml) |
| field_insight | process-centric | http://localhost:5800/docs | [field-insight.yaml](docs/api/field-insight.yaml) |
| notification | process-centric | http://localhost:5900/docs | [notification.yaml](docs/api/notification.yaml) |
| scheduler | business logic | http://localhost:5400/docs | [scheduler.yaml](docs/api/scheduler.yaml) |
| alert_rules | business logic | http://localhost:5410/docs | [alert-rules.yaml](docs/api/alert-rules.yaml) |
| command_policy | business logic | http://localhost:5420/docs | [command-policy.yaml](docs/api/command-policy.yaml) |
| identity | data | http://localhost:5200/docs | [identity.yaml](docs/api/identity.yaml) |
| schedule | data | http://localhost:5300/docs | [schedule.yaml](docs/api/schedule.yaml) |
| history | data | http://localhost:5700/docs | [history.yaml](docs/api/history.yaml) |
| field_adapter | adapter | http://localhost:5500/docs | [field-adapter.yaml](docs/api/field-adapter.yaml), MQTT: [field-adapter-mqtt.yaml](docs/api/field-adapter-mqtt.yaml) |
| weather_adapter | adapter | http://localhost:5510/docs | [weather-adapter.yaml](docs/api/weather-adapter.yaml), MQTT: [weather-adapter-mqtt.yaml](docs/api/weather-adapter-mqtt.yaml) |
| telegram_adapter | adapter | http://localhost:5520/docs | [telegram-adapter.yaml](docs/api/telegram-adapter.yaml) |
| llm_adapter | adapter | http://localhost:5530/docs | [llm-adapter.yaml](docs/api/llm-adapter.yaml) |
| central | field (simulated) | http://localhost:5100/docs | [central-http.yaml](docs/api/central-http.yaml), MQTT: [central-mqtt.yaml](docs/api/central-mqtt.yaml) |
| temperature sensor | field (simulated) | none (only inside the compose network) | [temperature.yaml](docs/api/temperature.yaml) |
| humidity sensor | field (simulated) | none (only inside the compose network) | [humidity.yaml](docs/api/humidity.yaml) |
| soil sensor | field (simulated) | none (MQTT only) | [soil.yaml](docs/api/soil.yaml) (AsyncAPI) |
| sprinkler | field (simulated) | none (MQTT only) | [sprinkler.yaml](docs/api/sprinkler.yaml) (AsyncAPI) |

To view the AsyncAPI files (`*-mqtt.yaml`, `soil.yaml`, `sprinkler.yaml`), paste them into [AsyncAPI Studio](https://studio.asyncapi.com).

### Tokens

Most routes need a JWT in the `Authorization: Bearer <token>` header. `/health` needs none, and neither does central.

- **Service token**, for the routes that only other services call. Create one from the repository root, with the `JWT_SECRET` of your `.env`:
  ```
  JWT_SECRET=... python -m common.tokens <name>
  ```
- **User token**, for the routes called on behalf of a signed-in user, such as irrigation_control, field_insight and the user routes of identity. The dashboard gets one when you sign in. For testing, with `DEV_LOGIN=1` in `.env`, identity also gives one for an allowed email: `POST http://localhost:5200/auth/dev-login` with `{"email": "..."}`.
