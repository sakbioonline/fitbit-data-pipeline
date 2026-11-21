from pathlib import Path

import fitbit_data_pipeline.Utility as util
from urllib.parse import urlencode

from flask import Flask, request

app = Flask(__name__)

# Flask route to handle the redirect URI after OAuth authorization

auth_path = Path.cwd() / 'auth_code.txt'
log = util.get_logger()

@app.route('/hello/', methods=['GET'])
def callback():
    # Extract the authorization code from the URL

    code = request.args.get('code')
    state = request.args.get('state')
    if not code:
        log.warning(f"Authorisation callback without a code (error: {request.args.get('error')})")
        return 'Authorisation was not completed. Please try again.', 400
    # The authorisation code is a credential: do not print or log it.
    log.info("Authorisation code received")
    with open(auth_path, "w") as file:
        file.write(f"https://localhost:105/hello/?{urlencode({'code': code, 'state': state})}")
    log.info(f"Redirect URL written to {auth_path}")
    return 'Authorization successfully received! You may close this tab', 200

if __name__ == '__main__':
    app.run(ssl_context='adhoc', port=105)