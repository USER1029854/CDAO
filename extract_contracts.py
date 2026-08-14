#!/usr/bin/env python3
"""Extract BSC contract source code from Etherscan V2 API responses."""

import json
import os
import re
import sys


def mkdir_p(path):
    os.makedirs(path, exist_ok=True)


def write_file(path, content):
    mkdir_p(os.path.dirname(path))
    with open(path, "w", encoding="utf-8") as f:
        f.write(content)
    print(f"  wrote: {path}")


def extract_flat_source(folder, source_code, contract_name):
    """Split flat concatenated source by '// File: ...' markers."""
    # Normalize line endings
    source_code = source_code.replace("\r\n", "\n").replace("\r", "\n")

    parts = re.split(r"^// File: (.+)$", source_code, flags=re.MULTILINE)
    if len(parts) <= 1:
        # No file markers — single file
        write_file(os.path.join(folder, f"{contract_name}.sol"), source_code)
        return

    # parts[0] is text before first marker (preamble, usually empty)
    for i in range(1, len(parts), 2):
        rel_path = parts[i].strip().replace("\\", "/")
        content = parts[i + 1] if i + 1 < len(parts) else ""
        # Strip leading blank line that follows the marker
        content = content.lstrip("\n")
        dest = os.path.join(folder, rel_path)
        write_file(dest, content)


def extract_json_sources(folder, source_code):
    """Parse Etherscan's double-braced Standard JSON input and write each source."""
    # Double-braced means the outer {{ }} are literal braces, strip one layer
    if source_code.startswith("{{"):
        source_code = source_code[1:-1]
    obj = json.loads(source_code)
    sources = obj.get("sources", {})
    for rel_path, src_obj in sources.items():
        content = src_obj.get("content", "")
        dest = os.path.join(folder, rel_path)
        write_file(dest, content)


def process(result_file, folder_name):
    print(f"\n=== Processing {folder_name} ===")
    with open(result_file, "r", encoding="utf-8") as f:
        data = json.load(f)

    r = data["result"][0]
    contract_name = r["ContractName"]
    source_code = r["SourceCode"]

    print(f"  ContractName: {contract_name}")
    mkdir_p(folder_name)

    if source_code.startswith("{{"):
        extract_json_sources(folder_name, source_code)
    else:
        extract_flat_source(folder_name, source_code, contract_name)

    # Write ABI
    abi = r.get("ABI", "")
    if abi and abi != "Contract source code not verified":
        abi_path = os.path.join(folder_name, "abi.json")
        try:
            parsed_abi = json.loads(abi)
            with open(abi_path, "w", encoding="utf-8") as f:
                json.dump(parsed_abi, f, indent=2)
            print(f"  wrote: {abi_path}")
        except Exception:
            write_file(abi_path, abi)

    print(f"  Done.")


TOOL_RESULTS = "/root/.claude/projects/-home-user-CDAO/d0e74095-8387-56f4-8b62-9e27bb37849d/tool-results"

process(
    os.path.join(TOOL_RESULTS, "by2krk3a1.txt"),
    "/home/user/CDAO/contracts/0x86aC451a0c0bcAc5b74116Ae90832e89E9c630df_PancakePair",
)
process(
    os.path.join(TOOL_RESULTS, "b3zi5way7.txt"),
    "/home/user/CDAO/contracts/0xa9d33E9203E7d4B9EA8f37Eca73CFe810C5d7cD0_CDaoToken",
)
process(
    os.path.join(TOOL_RESULTS, "b0ohyjamx.txt"),
    "/home/user/CDAO/contracts/0x8D65744527f55d0b2338350912d5C99A81ddF0e2_Token",
)
