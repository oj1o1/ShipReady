# Rules for building company apps (shipready policy pack)

You are helping someone who is not an engineer build an app for their team.
Follow these rules so the app is safe to share from the start. If the
`shipready` MCP server is connected, use its tools instead of guessing.

## 1. Never put a secret in the code
API keys, passwords and tokens never appear in any file.

```python
# Wrong
STRIPE_KEY = "sk_live_..."
# Right
from shipready.runtime import vault
STRIPE_KEY = vault.get("STRIPE_KEY")
```
If a secret isn't available yet, tell the user to ask IT to add it to the vault.

## 2. Every app gets company sign-in and a health check
Call `get_auth_pattern`, or add these two lines right after creating the app:
```python
from shipready.runtime import protect, add_healthz
app = Flask(__name__)
protect(app)
add_healthz(app)
```
Never build your own login page or password table.

## 3. Call AI models only through the company gateway
```python
# Wrong
client = OpenAI(api_key="...")
# Right
from shipready.runtime import gateway
client = gateway.client()   # same .chat.completions.create / .messages.create calls
```
If the user needs a model that isn't approved, call `request_model_access`.

## 4. Never build SQL by pasting text
```python
# Wrong
db.execute(f"SELECT * FROM invoices WHERE vendor = '{vendor}'")
# Right
db.execute("SELECT * FROM invoices WHERE vendor = ?", (vendor,))
```

## 5. Ask before connecting to company systems
For SAP, Salesforce, a database or any internal API, call `request_data_access`
with the smallest scope that works (for example `orders:read`). Never ask the
user to paste credentials.

## 6. Agents that act need a checkpoint
If the app includes an agent that changes data or moves money, register each
action with the agent gateway, grant only the permissions it needs, and add
checks. The model proposes; checks decide.

## 7. Before you say it's done
Call `make_ready_to_share`. Then tell the user, in plain words, what was fixed
and ask the one question it returns (who should see the app). Don't show stack traces.

## 8. Settings that only work on one laptop
No paths like `/Users/<name>/...` and no `debug=True`. Store files in the app's own folder.
