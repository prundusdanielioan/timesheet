import os
import json
import time
import shutil
import base64
import subprocess
from datetime import datetime
import requests

AZURE_DEVOPS_RESOURCE = "499b84ac-1321-427f-aa17-267ca6975798"
# az hands out its cached token until it is within minutes of expiring, so reuse it only up to then.
TOKEN_EXPIRY_MARGIN_SECONDS = 5 * 60

_az_token_cache = {"token": None, "expires_at": 0.0}


class AzureDevOpsAuthError(RuntimeError):
    pass


def _az_access_token(force_refresh=False):
    if (not force_refresh and _az_token_cache["token"]
            and time.time() < _az_token_cache["expires_at"] - TOKEN_EXPIRY_MARGIN_SECONDS):
        return _az_token_cache["token"]

    az = shutil.which('az') or next((p for p in ('/opt/homebrew/bin/az', '/usr/local/bin/az') if os.path.exists(p)), None)
    if not az:
        raise AzureDevOpsAuthError("The PAT was rejected and the Azure CLI (az) is not installed to get a token instead.")
    result = subprocess.run(
        [az, 'account', 'get-access-token', '--resource', AZURE_DEVOPS_RESOURCE, '-o', 'json'],
        capture_output=True, text=True,
    )
    if result.returncode != 0:
        raise AzureDevOpsAuthError(f"The PAT was rejected and `az account get-access-token` failed (try `az login`): {result.stderr.strip()}")

    token = json.loads(result.stdout)
    if token.get('expires_on'):
        expires_at = float(token['expires_on'])
    else:
        expires_at = datetime.strptime(token['expiresOn'], '%Y-%m-%d %H:%M:%S.%f').timestamp()
    _az_token_cache.update(token=token['accessToken'], expires_at=expires_at)
    return _az_token_cache["token"]


class AzureDevOpsService:
    def __init__(self, organization, project, pat_token):
        self.organization = organization
        self.project = project
        self.pat_token = pat_token if pat_token and pat_token != "your_pat_token_here" else None
        self.base_url = f"https://dev.azure.com/{organization}/{project}/_apis"
        self.org_url = f"https://dev.azure.com/{organization}/_apis"

        # Setup headers with Base64 encoded PAT
        credentials = f":{self.pat_token}"
        base64_credentials = base64.b64encode(credentials.encode('utf-8')).decode('utf-8')
        self.headers = {
            'Authorization': f'Basic {base64_credentials}',
            'Content-Type': 'application/json'
        }

    @staticmethod
    def _is_auth_failure(response):
        # An expired PAT gets a 401, or a 203/302 to the sign-in page instead of JSON.
        return response.status_code in (203, 302, 401) or (
            response.ok and 'json' not in response.headers.get('content-type', '')
        )

    def _request(self, method, url, **kwargs):
        """Try the PAT first, then a token from `az login`."""
        if self.pat_token:
            response = requests.request(method, url, headers=self.headers, allow_redirects=False, timeout=30, **kwargs)
            if not self._is_auth_failure(response):
                response.raise_for_status()
                return response

        response = self._bearer_request(_az_access_token(), method, url, **kwargs)
        if self._is_auth_failure(response):
            response = self._bearer_request(_az_access_token(force_refresh=True), method, url, **kwargs)
        if self._is_auth_failure(response):
            raise AzureDevOpsAuthError(
                f"Azure DevOps refused both the PAT and a fresh az token (HTTP {response.status_code}); try `az login`."
            )
        response.raise_for_status()
        return response

    @staticmethod
    def _bearer_request(token, method, url, **kwargs):
        headers = {'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'}
        return requests.request(method, url, headers=headers, allow_redirects=False, timeout=30, **kwargs)

    def test_connection(self):
        """Simple test to check if the connection works by fetching project details."""
        url = f"{self.base_url}?api-version=7.1"
        try:
            self._request('GET', url)
            return True
        except (requests.exceptions.RequestException, AzureDevOpsAuthError) as e:
            print(f"Connection failed: {e}")
            return False

    def get_my_active_tasks(self, email):
        """Query Azure DevOps for active Work Items assigned to the user."""
        url = f"{self.base_url}/wit/wiql?api-version=7.1"

        # WIQL (Work Item Query Language)
        # We look for anything assigned to you that is NOT closed or removed
        query_body = {
            "query": f"""
                Select [System.Id], [System.Title], [System.State], [System.WorkItemType]
                From WorkItems
                Where [System.AssignedTo] = '{email}'
                And [System.State] NOT IN ('Closed', 'Done', 'Resolved', 'Removed')
            """
        }

        response = self._request('POST', url, json=query_body)

        work_items_info = response.json().get('workItems', [])

        if not work_items_info:
            return []

        # Extract IDs
        ids = [str(item['id']) for item in work_items_info]

        # Now fetch the actual details (Titles, etc.) using the IDs
        return self.get_work_items_details(ids)

    def get_work_items_details(self, ids):
        if not ids:
            return []

        ids_str = ",".join(ids)
        url = f"{self.base_url}/wit/workitems?ids={ids_str}&api-version=7.1"
        response = self._request('GET', url)

        return response.json().get('value', [])

    def get_work_item_titles(self, ids):
        """{id: 'Type id: Title'}; ids that do not exist or are not visible are left out."""
        titles = {}
        for start in range(0, len(ids), 200):
            response = self._request('GET', f"{self.org_url}/wit/workitems", params={
                'ids': ','.join(ids[start:start + 200]),
                'fields': 'System.Title,System.WorkItemType',
                'errorPolicy': 'omit',
                'api-version': '7.1',
            })
            for item in response.json().get('value', []):
                if item:
                    fields = item['fields']
                    titles[str(item['id'])] = f"{fields['System.WorkItemType']} {item['id']}: {fields['System.Title']}"
        return titles
