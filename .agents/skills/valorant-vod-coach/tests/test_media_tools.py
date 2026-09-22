from __future__ import annotations

import json
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock


TEST_DIR = Path(__file__).resolve().parent
SCRIPTS_DIR = TEST_DIR.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import build_coarse_index  # noqa: E402
import capability_gate  # noqa: E402
import extract_evidence  # noqa: E402
import media_provenance  # noqa: E402
import probe_media  # noqa: E402


FFPROBE_JSON = {
    "format": {
        "format_name": "matroska,webm",
        "format_long_name": "Matroska / WebM",
        "duration": "2.000",
        "start_time": "0.000",
    },
    "streams": [
        {
            "index": 0,
            "codec_type": "video",
            "codec_name": "h264",
            "width": 1920,
            "height": 1080,
            "avg_frame_rate": "60/1",
            "time_base": "1/1000",
            "disposition": {"default": 1, "forced": 0},
        },
        {
            "index": 1,
            "codec_type": "audio",
            "codec_name": "opus",
            "sample_rate": "48000",
            "channels": 2,
            "channel_layout": "stereo",
            "tags": {"title": "Game + voice"},
            "disposition": {"default": 1, "forced": 0},
        },
    ],
}


MKVMERGE_JSON = {
    "container": {
        "type": "Matroska",
        "properties": {"duration": 2_000_000_000, "writing_application": "OBS"},
    },
    "tracks": [
        {
            "id": 0,
            "type": "video",
            "codec": "AVC/H.264",
            "properties": {
                "number": 1,
                "uid": 10,
                "pixel_dimensions": "1920x1080",
                "default_duration": 16_666_667,
                "default_track": True,
            },
        },
        {
            "id": 1,
            "type": "audio",
            "codec": "Opus",
            "properties": {
                "number": 2,
                "uid": 11,
                "audio_sampling_frequency": 48000,
                "audio_channels": 2,
                "track_name": "混合 音轨",
                "default_track": True,
            },
        },
    ],
}


def runtime_report(status: str = capability_gate.STATUS_PASS) -> dict:
    ready = status == capability_gate.STATUS_PASS
    return {
        "schema_version": capability_gate.SCHEMA_VERSION,
        "status": status,
        "required_tools_not_ready": [] if ready else ["ffmpeg", "ffprobe"],
        "tools": {
            "ffmpeg": {
                "status": capability_gate.STATUS_PASS if ready else capability_gate.STATUS_MISSING,
                "selected_path": sys.executable if ready else None,
                "version_line": "synthetic mocked ffmpeg runtime" if ready else None,
            },
            "ffprobe": {
                "status": capability_gate.STATUS_PASS if ready else capability_gate.STATUS_MISSING,
                "selected_path": sys.executable if ready else None,
                "version_line": "synthetic mocked ffprobe runtime" if ready else None,
            },
            "mkvmerge": {
                "status": capability_gate.STATUS_PASS,
                "selected_path": "C:/Fake Tools/mkvmerge.exe",
            },
        },
    }


def source_manifest(source: Path, source_id: str = "vod-test") -> dict:
    stat_result = source.stat()
    return {
        "schema_version": probe_media.SCHEMA_MANIFEST,
        "status": probe_media.STATUS_PASS,
        "metadata_probe_status": probe_media.STATUS_PASS,
        "source": {
            "source_id": source_id,
            "absolute_path": str(source.resolve()),
            "file_name": source.name,
            "extension": ".mkv",
            "size_bytes": stat_result.st_size,
            "mtime_ns": stat_result.st_mtime_ns,
            "filesystem_device": stat_result.st_dev,
            "filesystem_inode": stat_result.st_ino,
        },
        "container": {"duration_ms": 2000, "start_ms": 0},
        "safety": {"source_stat_unchanged": True},
    }


def track_map(source_id: str = "vod-test") -> dict:
    return {
        "schema_version": probe_media.SCHEMA_TRACK_MAP,
        "status": probe_media.STATUS_PASS,
        "source_id": source_id,
        "selected_backend": "ffprobe",
        "mapping_status": "HOLD_SEMANTIC_MAPPING",
        "tracks": [
            {
                "track_id": "ffprobe:0",
                "backend_track_id": 0,
                "type": "video",
                "video": {
                    "width": 2,
                    "height": 3,
                    "nominal_fps": "60",
                },
            },
            {
                "track_id": "ffprobe:1",
                "backend_track_id": 1,
                "type": "audio",
                "semantic_role": {
                    "status": "UNVERIFIED",
                    "label": None,
                    "basis": "single mixed stream",
                },
            },
        ],
    }


def write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def fake_png(width: int = 2, height: int = 3) -> bytes:
    return b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + struct.pack(">II", width, height)


class CapabilityGateTests(unittest.TestCase):
    def test_discovery_order_is_explicit_project_home_path(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            explicit = root / "explicit" / "ffmpeg.exe"
            project_tool = root / ".tools" / "ffmpeg.exe"
            home_tool = root / "ffmpeg-home" / "ffmpeg.exe"
            path_tool = root / "path" / "ffmpeg.exe"
            for path in (project_tool, home_tool, path_tool):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"fixture")
            candidates = capability_gate.candidate_paths(
                "ffmpeg",
                explicit_path=str(explicit),
                project_root=root,
                environ={"FFMPEG_HOME": str(home_tool.parent)},
                path_finder=lambda _: str(path_tool),
            )
            self.assertEqual(
                [candidate.source for candidate in candidates],
                ["explicit", "project_dot_tools", "FFMPEG_HOME", "PATH"],
            )

    def test_missing_required_tools_is_hold_without_download(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            report = capability_gate.discover_runtime(
                project_root=temporary,
                environ={},
                path_finder=lambda _: None,
            )
            self.assertEqual(report["status"], capability_gate.STATUS_HOLD_RUNTIME)
            self.assertEqual(report["required_tools_not_ready"], ["ffmpeg", "ffprobe"])
            self.assertFalse(report["policy"]["automatic_download"])
            self.assertFalse(report["policy"]["automatic_install"])

    def test_capability_report_rejects_output_outside_run_root(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            outside = root / "work" / "elsewhere" / "capability.json"
            with mock.patch.object(
                capability_gate, "discover_runtime", return_value=runtime_report()
            ):
                code = capability_gate.main(
                    ["--project-root", str(root), "--output", str(outside)]
                )
            self.assertEqual(code, 2)
            self.assertFalse(outside.exists())


class MetadataProbeTests(unittest.TestCase):
    def test_supported_suffixes_match_preparation_admission(self):
        from valorant_prep.contracts import MEDIA_SUFFIXES
        self.assertEqual(probe_media.MEDIA_SUFFIXES, MEDIA_SUFFIXES)

    def test_single_audio_stream_never_gets_speaker_attribution(self) -> None:
        normalized = probe_media.normalize_ffprobe(FFPROBE_JSON)
        audio = [track for track in normalized.tracks if track["type"] == "audio"]
        self.assertEqual(len(audio), 1)
        self.assertEqual(audio[0]["semantic_role"]["status"], "UNVERIFIED")
        self.assertIsNone(audio[0]["semantic_role"]["label"])
        self.assertIn("speaker", audio[0]["semantic_role"]["basis"])

    def test_mkvmerge_metadata_fallback_does_not_clear_runtime_hold(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "录像 空格.mkv"
            source.write_bytes(b"fake mkv")
            output = root / "work" / "vod-runs" / "run-1"
            hold_runtime = runtime_report(capability_gate.STATUS_HOLD_RUNTIME)
            with mock.patch.object(
                capability_gate, "discover_runtime", return_value=hold_runtime
            ), mock.patch.object(
                probe_media, "_run_json_backend", return_value=MKVMERGE_JSON
            ) as backend:
                result = probe_media.probe_source(
                    source, output, project_root=root
                )
            self.assertEqual(result.status, probe_media.STATUS_HOLD_RUNTIME)
            self.assertEqual(result.metadata_status, probe_media.STATUS_PASS)
            self.assertEqual(result.selected_backend, "mkvmerge")
            backend.assert_called_once()
            mapped = json.loads(result.track_map_path.read_text(encoding="utf-8"))
            audio = [track for track in mapped["tracks"] if track["type"] == "audio"]
            self.assertEqual(audio[0]["semantic_role"]["status"], "UNVERIFIED")
            self.assertTrue(mapped["mapping_status"].startswith("HOLD"))


class MediaProvenanceTests(unittest.TestCase):
    def test_tool_replacement_invalidates_generation_identity(self):
        work = SCRIPTS_DIR.parents[3] / "work" / "vod-runs"
        work.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="producer-test-", dir=work) as directory:
            base = Path(directory)
            source = base / "external-fixture.mkv"
            source.write_bytes(b"immutable synthetic source")
            before = source.stat()
            runtime = runtime_report()
            for name in ("ffmpeg", "ffprobe"):
                tool = base / (name + ".fixture")
                tool.write_bytes(b"synthetic executable identity only")
                runtime["tools"][name]["selected_path"] = str(tool)
            identity = media_provenance.build_identity(
                producer="coarse", script_path=Path(build_coarse_index.__file__),
                helper_paths=[Path(media_provenance.__file__)], manifest=source_manifest(source),
                runtime=runtime, track_map=track_map(), extraction_config={"video_stream_index": 0, "interval_ms": 1000})
            media_provenance.assert_unchanged(identity, SCRIPTS_DIR)
            tool = Path(runtime["tools"]["ffmpeg"]["selected_path"])
            tool.write_bytes(b"different synthetic executable version")
            with self.assertRaisesRegex(media_provenance.ProvenanceError, "executable changed"):
                media_provenance.assert_unchanged(identity, SCRIPTS_DIR)
            self.assertEqual((source.stat().st_size, source.stat().st_mtime_ns), (before.st_size, before.st_mtime_ns))

    def test_unavailable_tool_version_cannot_get_a_current_stamp(self):
        runtime = runtime_report()
        runtime["tools"]["ffmpeg"].pop("version_line")
        with self.assertRaisesRegex(media_provenance.ProvenanceError, "version"):
            media_provenance.build_identity(
                producer="native", script_path=Path(extract_evidence.__file__), helper_paths=[],
                manifest={"source": {}}, runtime=runtime, extraction_config={"video_stream_index": 0})


class CoarseIndexTests(unittest.TestCase):
    def test_showinfo_parser_returns_actual_pts(self) -> None:
        stderr = (
            b"[Parsed_showinfo_2] n:   0 pts: 0 pts_time:0\n"
            b"[Parsed_showinfo_2] n:   1 pts: 1001 pts_time:1.001\n"
        )
        self.assertEqual(build_coarse_index.parse_showinfo_pts(stderr), [0, 1001])

    def test_missing_runtime_writes_no_locator_artifact(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "work" / "vod-runs" / "run"
            with mock.patch.object(
                capability_gate,
                "discover_runtime",
                return_value=runtime_report(capability_gate.STATUS_HOLD_RUNTIME),
            ):
                result = build_coarse_index.build_index(
                    Path(temporary) / "missing.json", output, project_root=temporary
                )
            self.assertEqual(result["status"], build_coarse_index.STATUS_HOLD_RUNTIME)
            self.assertFalse((output / "coarse-index.jsonl").exists())

    def test_index_rows_are_locator_only_with_observed_pts(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source.mkv"
            source.write_bytes(b"source")
            output = root / "work" / "vod-runs" / "run"
            manifest_path = output / "source-manifest.json"
            write_json(manifest_path, source_manifest(source))
            write_json(output / "track-map.json", track_map())

            def fake_extract(
                ffmpeg: Path,
                source_path: Path,
                staging: Path,
                **kwargs: object,
            ) -> list[int]:
                (staging / "node-000001.jpg").write_bytes(b"jpeg-1")
                (staging / "node-000002.jpg").write_bytes(b"jpeg-2")
                return [0, 1000]

            with mock.patch.object(
                capability_gate, "discover_runtime", return_value=runtime_report()
            ), mock.patch.object(
                build_coarse_index, "_run_coarse_extraction", side_effect=fake_extract
            ):
                result = build_coarse_index.build_index(
                    manifest_path, output, project_root=root
                )
            self.assertEqual(result["status"], build_coarse_index.STATUS_PASS)
            rows = [
                json.loads(line)
                for line in (output / "coarse-index.jsonl").read_text(encoding="utf-8").splitlines()
            ]
            self.assertEqual([row["locator"]["actual_pts_ms"] for row in rows], [0, 1000])
            self.assertTrue(all(row["evidence_scope"] == "LOCATOR_ONLY" for row in rows))
            self.assertTrue(all("sub-second" in row["claim_policy"] for row in rows))
            identity = rows[0]["producer_identity"]
            self.assertEqual(identity["producer"], "coarse")
            self.assertEqual(identity["source_manifest_sha256"], media_provenance.canonical_sha256(source_manifest(source)))
            self.assertEqual(identity["extraction_config"]["video_stream_index"], 0)
            self.assertEqual(identity["fingerprint_sha256"], media_provenance.canonical_sha256(
                {key: value for key, value in identity.items() if key != "fingerprint_sha256"}))


class EvidenceExtractionTests(unittest.TestCase):
    def _inputs(
        self, base: Path, *, include_audio: bool = False
    ) -> tuple[Path, Path, Path, Path, Path, Path]:
        project = base / "project"
        source = base / "source.mkv"
        source.write_bytes(b"source")
        output = project / "work" / "vod-runs" / "run"
        manifest_path = output / "source-manifest.json"
        track_path = output / "track-map.json"
        request_path = output / "evidence-request.json"
        write_json(manifest_path, source_manifest(source))
        write_json(track_path, track_map())
        write_json(
            request_path,
            {
                "schema_version": extract_evidence.SCHEMA_REQUEST,
                "source_id": "vod-test",
                "include_audio": include_audio,
                "events": [
                    {
                        "event_id": "R01-first-contact",
                        "round_id": "R01",
                        "window_start_ms": 0,
                        "window_end_ms": 1000,
                        "reason": "verify first-shot ordering",
                    }
                ],
            },
        )
        return project, source, manifest_path, track_path, request_path, output

    def test_audio_request_holds_without_placeholder_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            project, _, manifest, tracks, request, output = self._inputs(
                base, include_audio=True
            )
            with mock.patch.object(
                capability_gate, "discover_runtime", return_value=runtime_report()
            ):
                result = extract_evidence.extract_evidence(
                    manifest, tracks, request, output, project_root=project
                )
            self.assertEqual(result["status"], extract_evidence.STATUS_HOLD_AUDIO)
            self.assertFalse((output / "event-windows.jsonl").exists())
            self.assertFalse((output / "evidence-native").exists())

    def test_native_window_requires_observed_pts_and_native_dimensions(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            project, _, manifest, tracks, request, output = self._inputs(base)
            full_pts = [round(index * 1000 / 60) for index in range(60)]

            def fake_extract(
                ffmpeg: Path,
                source: Path,
                event_dir: Path,
                **kwargs: object,
            ) -> list[int]:
                for index in range(len(full_pts)):
                    (event_dir / f"frame-{index + 1:06d}.png").write_bytes(
                        fake_png()
                    )
                return full_pts

            with mock.patch.object(
                capability_gate, "discover_runtime", return_value=runtime_report()
            ), mock.patch.object(
                extract_evidence, "_run_reference_pts", return_value=full_pts
            ), mock.patch.object(
                extract_evidence, "_run_native_window", side_effect=fake_extract
            ):
                result = extract_evidence.extract_evidence(
                    manifest, tracks, request, output, project_root=project
                )
            self.assertEqual(result["status"], extract_evidence.STATUS_PASS)
            rows = [
                json.loads(line)
                for line in (output / "event-windows.jsonl").read_text(encoding="utf-8").splitlines()
            ]
            self.assertEqual(rows[0]["actual_pts"]["frame_count"], 60)
            self.assertEqual(
                rows[0]["coverage_integrity"]["status"],
                extract_evidence.COVERAGE_PASS,
            )
            self.assertEqual(
                rows[0]["actual_pts"]["status"],
                "COVERAGE_VERIFIED_AGAINST_FFPROBE_FRAME_PTS",
            )
            self.assertEqual(rows[0]["evidence_scope"], "NATIVE_VISUAL_FRAMES")
            self.assertTrue(all(asset["native_resolution_verified"] for asset in rows[0]["assets"]))
            self.assertTrue(all(asset["interpolated"] is False for asset in rows[0]["assets"]))
            self.assertEqual(rows[0]["audio_status"], "NOT_EXTRACTED")
            identity = rows[0]["producer_identity"]
            self.assertEqual(identity["producer"], "native")
            self.assertEqual(identity["script"]["sha256"], media_provenance.file_sha256(Path(extract_evidence.__file__)))
            self.assertEqual(identity["tools"]["ffmpeg"]["file_fingerprint"], media_provenance.file_fingerprint(Path(sys.executable)))
            self.assertEqual(identity["track_map_sha256"], media_provenance.canonical_sha256(track_map()))

    def test_one_second_sixty_fps_with_two_frames_is_hold_and_writes_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            project, source, manifest, tracks, request, output = self._inputs(base)
            full_pts = [round(index * 1000 / 60) for index in range(60)]
            before_bytes = source.read_bytes()
            before_stat = source.stat()

            def sparse_extract(
                ffmpeg: Path,
                source_path: Path,
                event_dir: Path,
                **kwargs: object,
            ) -> list[int]:
                (event_dir / "frame-000001.png").write_bytes(fake_png())
                (event_dir / "frame-000002.png").write_bytes(fake_png())
                return [0, 1000]

            with mock.patch.object(
                capability_gate, "discover_runtime", return_value=runtime_report()
            ), mock.patch.object(
                extract_evidence, "_run_reference_pts", return_value=full_pts
            ), mock.patch.object(
                extract_evidence, "_run_native_window", side_effect=sparse_extract
            ):
                result = extract_evidence.extract_evidence(
                    manifest, tracks, request, output, project_root=project
                )

            self.assertEqual(
                result["status"], extract_evidence.STATUS_HOLD_EXTRACTION
            )
            self.assertIn(extract_evidence.COVERAGE_HOLD, result["detail"])
            self.assertTrue(
                "PTS_COUNT_MISMATCH" in result["detail"]
                or "EXPECTED_MINIMUM_NOT_MET" in result["detail"]
            )
            self.assertFalse((output / "event-windows.jsonl").exists())
            self.assertFalse((output / "evidence-native").exists())
            after_stat = source.stat()
            self.assertEqual(source.read_bytes(), before_bytes)
            self.assertEqual(before_stat.st_size, after_stat.st_size)
            self.assertEqual(before_stat.st_mtime_ns, after_stat.st_mtime_ns)
            self.assertEqual(before_stat.st_dev, after_stat.st_dev)
            self.assertEqual(before_stat.st_ino, after_stat.st_ino)

    def test_sparse_vfr_reference_is_hold_even_when_sequences_match(self) -> None:
        coverage = extract_evidence.assess_native_coverage(
            [0, 1000],
            [0, 1000],
            start_pts_ms=0,
            end_pts_ms=1000,
            nominal_fps=extract_evidence.Decimal("60"),
        )
        self.assertEqual(coverage["status"], extract_evidence.COVERAGE_HOLD)
        self.assertIn("PTS_GAP_EXCEEDS_LIMIT", coverage["violations"])
        self.assertGreater(coverage["expected_minimum_frames"], 2)

    def test_variable_frame_rate_uses_actual_reference_pts_conservatively(self) -> None:
        pts = [0, 33, 83, 116, 166]
        coverage = extract_evidence.assess_native_coverage(
            pts,
            pts,
            start_pts_ms=0,
            end_pts_ms=200,
            nominal_fps=extract_evidence.Decimal("30"),
        )
        self.assertEqual(coverage["status"], extract_evidence.COVERAGE_PASS)
        self.assertEqual(
            coverage["timing_model"], "VFR_OR_DROPPED_FROM_REFERENCE_PTS"
        )

    def test_output_outside_run_root_is_hold_and_not_created(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            project, _, manifest, tracks, request, _ = self._inputs(base)
            outside = project / "outside"
            with mock.patch.object(
                capability_gate, "discover_runtime", return_value=runtime_report()
            ):
                result = extract_evidence.extract_evidence(
                    manifest, tracks, request, outside, project_root=project
                )
            self.assertEqual(result["status"], extract_evidence.STATUS_HOLD_REQUEST)
            self.assertFalse(outside.exists())


if __name__ == "__main__":
    unittest.main()
