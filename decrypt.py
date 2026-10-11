import base64
import json

cookie = "g0u4fe3qldetuqdveqg43cegc1"
payload = cookie.split(".")[0]

# Base64 needs padding
payload += "=" * (-len(payload) % 4)

decoded = base64.urlsafe_b64decode(payload)

print(decoded.decode())