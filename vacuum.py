#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import argparse
import json
import tarfile
import time
from pathlib import Path
from urllib import request
from urllib.error import HTTPError

# -------------------- constants --------------------

JOPLIN_PORT_RANGE = (41184, 41194)
JOPLIN_PING_RESPONSE = "JoplinClipperServer"
BASE_URL_TEMPLATE = "http://127.0.0.1:{}"
TOKEN_FILE = ".joplin_token"

JOPLIN_RESOURCES_PATH = "resources/"
JOPLIN_RESOURCE_ID_LEN = 32

# -------------------- helpers --------------------


def url(port, path):
    return BASE_URL_TEMPLATE.format(port) + path


# -------------------- joplin api --------------------


def get_joplin_port():
    for port in range(*JOPLIN_PORT_RANGE):
        try:
            with request.urlopen(url(port, "/ping"), timeout=1) as f:
                if f.read().decode("utf-8") == JOPLIN_PING_RESPONSE:
                    print(f"Joplin found on port {port}")
                    return port
        except Exception:
            pass

    raise RuntimeError("Cannot find running Joplin Web Clipper service")


def request_auth_token(port):
    payload = json.dumps({"appName": "joplin-vacuum-cleaner"}).encode("utf-8")

    req = request.Request(url(port, "/auth"), data=payload, headers={"Content-Type": "application/json"}, method="POST")

    with request.urlopen(req) as f:
        resp = json.loads(f.read().decode("utf-8"))
        return resp["auth_token"]


def wait_for_authorization(port, auth_token, timeout=60):
    check_url = url(port, f"/auth/check?auth_token={auth_token}")
    start = time.time()

    print("Waiting for authorization in Joplin...")

    while True:
        try:
            with request.urlopen(check_url) as f:
                resp = json.loads(f.read().decode("utf-8"))

                status = resp.get("status")
                if status == "accepted":
                    print("Authorization accepted.")
                    return resp["token"]

                if status == "denied":
                    raise RuntimeError("Authorization denied by user")

        except HTTPError as e:
            if e.code != 503:
                raise

            if time.time() - start > timeout:
                raise RuntimeError("Authorization timeout")

            time.sleep(1)


def get_api_token(port):
    if Path(TOKEN_FILE).exists():
        try:
            with open(TOKEN_FILE, "r", encoding="utf-8") as f:
                token = json.load(f)["token"]
                print("Using saved API token")
                return token
        except Exception:
            Path(TOKEN_FILE).unlink(missing_ok=True)

    auth_token = request_auth_token(port)
    print("Authorization requested. Please approve in Joplin.")

    final_token = wait_for_authorization(port, auth_token)

    with open(TOKEN_FILE, "w", encoding="utf-8") as f:
        json.dump({"token": final_token}, f)

    return final_token


def get_all_resources(port, token, limit):
    page = 1
    resources = []

    if limit is None or not (0 < limit <= 100):
        limit = 50

    while True:
        req_url = url(port, f"/resources?token={token}&limit={limit}&page={page}")

        with request.urlopen(req_url) as f:
            resp = json.loads(f.read().decode("utf-8"))

        resources.extend(resp["items"])
        print(f"Fetched page {page}, total {len(resources)}")

        if not resp["has_more"]:
            break

        page += 1

    return resources


def delete_resource(port, token, resource_id):
    req = request.Request(url(port, f"/resources/{resource_id}?token={token}"), method="DELETE")

    with request.urlopen(req):
        pass


# -------------------- jex --------------------


def read_jex_resources(jex_path):
    with tarfile.open(jex_path, "r") as f:
        members = f.getmembers()

    return [
        m.name.replace(JOPLIN_RESOURCES_PATH, "")[:JOPLIN_RESOURCE_ID_LEN]
        for m in members
        if m.name.startswith(JOPLIN_RESOURCES_PATH)
    ]


# -------------------- logic --------------------


def diff(referred, all_resources):
    id_to_title = {r["id"]: r["title"] for r in all_resources}

    referred_set = set(referred)
    all_set = set(id_to_title.keys())

    if not referred_set.issubset(all_set):
        raise RuntimeError("Sanity check failed")

    orphaned = sorted(all_set - referred_set)

    print(f"\nOrphaned attachments: {len(orphaned)}")
    print("--------------------------------------")
    for rid in orphaned:
        print(f"{rid} - {id_to_title[rid]}")
    print("--------------------------------------\n")

    return orphaned


# -------------------- main --------------------


def main():
    parser = argparse.ArgumentParser(description="Joplin Vacuum Cleaner")

    parser.add_argument("jex_path", help="Path to exported JEX file")
    parser.add_argument("--port", type=int, help="Joplin port")
    parser.add_argument("--limit", type=int, default=50)
    parser.add_argument("--confirm", action="store_true")
    parser.add_argument("--test-del-1", action="store_true")

    args = parser.parse_args()

    port = args.port or get_joplin_port()
    token = get_api_token(port)

    referred = read_jex_resources(args.jex_path)
    all_resources = get_all_resources(port, token, args.limit)

    orphaned = diff(referred, all_resources)

    if not orphaned:
        print("Nothing to clean.")
        return

    if not args.confirm:
        print("Dry run only. Use --confirm to delete.")
        return

    to_delete = orphaned[:1] if args.test_del_1 else orphaned

    for i, rid in enumerate(to_delete, 1):
        print(f"Deleting {i}/{len(to_delete)}: {rid}")
        delete_resource(port, token, rid)

    print("Done.")


if __name__ == "__main__":
    main()
