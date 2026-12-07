#!/usr/bin/env python3
"""Build a Linux recorder variant in a fresh directory using the pinned build hook."""

import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess


def build(root, frames):
    root = root.resolve()
    root.mkdir(parents=True, exist_ok=False)
    plugin = Path("linux/flutter/ephemeral/.plugin_symlinks/flutter_recorder").resolve()
    hook_root = Path(".dart_tool/hooks_runner/flutter_recorder")
    for path in sorted(hook_root.glob("*/input.json")):
        config = json.loads(path.read_text())
        code = config["config"].get("extensions", {}).get("code_assets", {})
        if (
            config["config"].get("linking_enabled")
            and code.get("target_os") == "linux"
            and code.get("target_architecture") == "x64"
            and code.get("c_compiler")
            and Path(config["package_root"]) == plugin
        ):
            break
    else:
        raise ValueError(
            "Build the Linux Flutter app first to configure its native hook"
        )
    src = root / "plugin"
    for folder in ("src", "linux", "xiph", "hook"):
        shutil.copytree(plugin / folder, src / folder)
    capture = src / "src/capture.cpp"
    digest = hashlib.sha256(capture.read_bytes()).hexdigest()
    if digest != "44b89b0f95960c464120ea0744aeb6b59c3c93bfa37e717ecd0bd08630c4f177":
        raise ValueError("Expected the pinned flutter_recorder 2.0.8 capture.cpp")
    if frames == 1024:
        content = capture.read_text()
        capture.write_text(
            content.replace(
                "#define STREAM_BUFFER_SIZE (BUFFER_SIZE * 2)",
                "#define STREAM_BUFFER_SIZE BUFFER_SIZE",
            )
        )
    config.update(
        package_root=f"{src}/",
        out_dir_shared=f"{root}/shared/",
        out_file=str(root / "output.json"),
    )
    config_path = root / "input.json"
    config_path.write_text(json.dumps(config, indent=2))
    subprocess.run(
        [
            "dart",
            f"--packages={Path('.dart_tool/package_config.json').resolve()}",
            str(src / "hook/build.dart"),
            f"--config={config_path}",
        ],
        check=True,
    )
    assets = json.loads((root / "output.json").read_text())["assets"]
    (lib,) = (
        Path(a["encoding"]["file"])
        for a in assets
        if a["encoding"]["id"] == "package:flutter_recorder/src/flutter_recorder.h"
    )
    shutil.copyfile(lib, root / lib.name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("frames", type=int, choices=[1024, 2048])
    args = parser.parse_args()
    build(args.output, args.frames)
