"""config 的离线测试。"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from gradus.ai import envfile
from gradus.ai.base import ModelSpec
from gradus.coding import config
from gradus.coding.config import (
    DEFAULT_CONTEXT_WINDOW,
    DEFAULT_MAX_OUTPUT_TOKENS,
    ConfigError,
    load,
    save_active,
    save_keep_preset,
    save_models,
    with_active,
    with_choice,
)

FULL_ENV = {
    "GRADUS_PROVIDER": "openai_compat",
    "GRADUS_MODEL": "deepseek-chat",
    "GRADUS_BASE_URL": "https://api.deepseek.com/v1",
    "GRADUS_API_KEY": "sk-test",
}


class ContextBudgetConfigTest(unittest.TestCase):
    """上下文预算的两个可调项：不填走推导，填了要校验。"""

    def test_defaults_to_derivation(self):
        settings = load(env=FULL_ENV)

        self.assertIsNone(settings.context_reserve_tokens)
        self.assertIsNone(settings.context_keep_tokens)

    def test_reads_overrides(self):
        settings = load(
            env=dict(
                FULL_ENV,
                GRADUS_CONTEXT_RESERVE="8192",
                GRADUS_CONTEXT_KEEP="40000",
            )
        )

        self.assertEqual(settings.context_reserve_tokens, 8_192)
        self.assertEqual(settings.context_keep_tokens, 40_000)

    def test_rejects_non_positive_override(self):
        for name in ("GRADUS_CONTEXT_RESERVE", "GRADUS_CONTEXT_KEEP"):
            with self.subTest(name=name):
                with self.assertRaises(ConfigError):
                    load(env=dict(FULL_ENV, **{name: "0"}))

class RequestHeadersConfigTest(unittest.TestCase):
    """自定义请求头：文件里是对象，环境里是 `k=v;k=v`，后者按名字覆盖前者。"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.path = Path(self._tmp.name) / "config.json"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _write(self, payload) -> Path:
        self.path.write_text(json.dumps(payload), encoding="utf-8")
        return self.path

    def test_defaults_to_empty(self):
        self.assertEqual(load(env=FULL_ENV).headers, {})

    def test_reads_object_from_file(self):
        path = self._write(
            {
                "service": "opencode-go",
                "model": "deepseek-v4.1-flash",
                "api_key": "sk-test",
                "headers": {"x-opencode-session": "{run}"},
            }
        )

        settings = load(config=path)

        self.assertEqual(settings.headers, {"x-opencode-session": "{run}"})
        self.assertEqual(settings.spec.provider, "openai_compat")
        self.assertEqual(
            settings.spec.base_url, "https://opencode.ai/inference/go/v1"
        )

    def test_env_header_overrides_file_by_name(self):
        path = self._write(
            {
                "service": "opencode-go",
                "model": "deepseek-v4.1-flash",
                "api_key": "sk-test",
                "headers": {"x-opencode-session": "from-file", "x-org": "file-org"},
            }
        )

        settings = load(
            env=dict(FULL_ENV, GRADUS_HEADERS="x-opencode-session=from-env"),
            config=path,
        )

        self.assertEqual(settings.headers["x-opencode-session"], "from-env")
        self.assertEqual(settings.headers["x-org"], "file-org")

    def test_env_headers_parsed_from_string(self):
        settings = load(env=dict(FULL_ENV, GRADUS_HEADERS="a=1; b=2 ;"))

        self.assertEqual(settings.headers, {"a": "1", "b": "2"})

    def test_rejects_bad_env_syntax(self):
        with self.assertRaises(ConfigError):
            load(env=dict(FULL_ENV, GRADUS_HEADERS="not-a-pair"))

    def test_rejects_non_object_headers(self):
        path = self._write(
            {
                "service": "opencode-go",
                "model": "m",
                "api_key": "k",
                "headers": ["x-opencode-session=1"],
            }
        )

        with self.assertRaises(ConfigError):
            load(config=path)

    def test_rejects_non_string_header_value(self):
        path = self._write(
            {
                "service": "opencode-go",
                "model": "m",
                "api_key": "k",
                "headers": {"x-org": 1},
            }
        )

        with self.assertRaises(ConfigError):
            load(config=path)

    def test_save_models_keeps_headers(self):
        path = self._write(
            {
                "service": "opencode-go",
                "model": "deepseek-v4.1-flash",
                "api_key": "sk-test",
                "headers": {"x-opencode-session": "{run}"},
            }
        )

        save_models(path, [{"name": "Go", "service": "opencode-go", "model": "m"}])

        payload = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(payload["headers"], {"x-opencode-session": "{run}"})
        # 写完还能再读回来
        self.assertEqual(load(config=path).headers["x-opencode-session"], "{run}")


class ModelCapabilityTest(unittest.TestCase):
    """窗口默认按工作预算给；能力上限单独记录；显式值只能往下压。"""

    MODEL = "deepseek-v4.1-flash"
    ENV = {
        "GRADUS_SERVICE": "opencode-go",
        "GRADUS_MODEL": MODEL,
        "GRADUS_API_KEY": "sk-test",
    }

    def test_window_defaults_to_working_budget(self):
        settings = load(env=dict(self.ENV))

        self.assertEqual(settings.spec.context_window, DEFAULT_CONTEXT_WINDOW)
        self.assertEqual(settings.spec.window_limit, 1_000_000)

    def test_output_stays_conservative_but_records_the_limit(self):
        settings = load(env=dict(self.ENV))

        # `max_output_tokens` 会原样进请求：能力 384k 不代表每次都要 384k。
        self.assertEqual(settings.spec.max_output_tokens, DEFAULT_MAX_OUTPUT_TOKENS)
        self.assertEqual(settings.spec.output_limit, 384_000)

    def test_explicit_window_is_kept_when_below_the_limit(self):
        settings = load(env=dict(self.ENV, GRADUS_CONTEXT_WINDOW="200000"))

        self.assertEqual(settings.spec.context_window, 200_000)
        self.assertEqual(settings.spec.window_limit, 1_000_000)

    def test_explicit_window_above_the_limit_is_capped(self):
        settings = load(env=dict(self.ENV, GRADUS_CONTEXT_WINDOW="2000000"))

        self.assertEqual(settings.spec.context_window, 1_000_000)

    def test_unknown_model_falls_back_to_the_default_window(self):
        settings = load(env=dict(self.ENV, GRADUS_MODEL="nobody-verified-this"))

        self.assertEqual(settings.spec.context_window, DEFAULT_CONTEXT_WINDOW)
        self.assertIsNone(settings.spec.window_limit)

    def test_explicit_output_above_the_limit_is_capped(self):
        settings = load(env=dict(self.ENV, GRADUS_MAX_OUTPUT_TOKENS="999999"))

        self.assertEqual(settings.spec.max_output_tokens, 384_000)

    def test_keep_preset_defaults_and_validates(self):
        self.assertEqual(load(env=dict(self.ENV)).keep_preset, "balanced")
        self.assertEqual(
            load(env=dict(self.ENV, GRADUS_KEEP_PRESET="aggressive")).keep_preset,
            "aggressive",
        )
        with self.assertRaises(ConfigError):
            load(env=dict(self.ENV, GRADUS_KEEP_PRESET="whatever"))

    def test_probe_limits_is_off_by_default(self):
        self.assertFalse(load(env=dict(self.ENV)).probe_limits)
        self.assertTrue(load(env=dict(self.ENV, GRADUS_PROBE_LIMITS="1")).probe_limits)

    def _activate(self, entry: dict) -> object:
        path = Path(tempfile.mkdtemp()) / "config.json"
        path.write_text(
            json.dumps({"models": [entry], "active": entry["name"]}),
            encoding="utf-8",
        )
        with patch.dict("os.environ", {}, clear=True):
            settings = load(
                env=dict(self.ENV, GRADUS_CONTEXT_WINDOW="200000"), config=path
            )
            return with_active(settings)

    def test_model_entry_without_window_keeps_the_session_window(self):
        """切模型不该把用户显式配的窗口悄悄改回默认值。"""
        merged = self._activate(
            {"name": "entry", "service": "kimi-compat", "model": "kimi-k3"}
        )

        self.assertEqual(merged.spec.model, "kimi-k3")
        self.assertEqual(merged.spec.context_window, 200_000)

    def test_model_entry_with_its_own_window_wins(self):
        merged = self._activate(
            {
                "name": "entry",
                "service": "kimi-compat",
                "model": "kimi-k3",
                "context_window": 32_000,
            }
        )

        self.assertEqual(merged.spec.context_window, 32_000)


class KeepPresetSaveTest(unittest.TestCase):
    """界面改保留量预设：写回顶层，默认值就不写，其它字段原样保留。"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.path = Path(self._tmp.name) / "config.json"
        self.path.write_text(
            json.dumps(
                {
                    "service": "kimi-compat",
                    "model": "kimi-k3",
                    "api_key": "sk-test",
                    "models": [{"name": "kimi", "service": "kimi-compat", "model": "kimi-k3"}],
                }
            ),
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_writes_the_preset(self):
        save_keep_preset(self.path, "aggressive")

        payload = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(payload["keep_preset"], "aggressive")
        # 其它顶层字段一个都不能动
        self.assertEqual(payload["service"], "kimi-compat")
        self.assertEqual(load(config=self.path).keep_preset, "aggressive")

    def test_default_preset_is_not_written(self):
        save_keep_preset(self.path, "aggressive")
        save_keep_preset(self.path, "balanced")

        payload = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertNotIn("keep_preset", payload)
        self.assertEqual(load(config=self.path).keep_preset, "balanced")

    def test_rejects_unknown_preset(self):
        with self.assertRaises(ConfigError):
            save_keep_preset(self.path, "whatever")

    def test_models_save_keeps_the_preset(self):
        """两条写路径互不打扰：保存候选表不能把刚改的预设抹掉。"""
        save_keep_preset(self.path, "aggressive")

        save_models(
            self.path,
            [{"name": "kimi", "service": "kimi-compat", "model": "kimi-k3", "api_key": ""}],
        )

        self.assertEqual(
            json.loads(self.path.read_text(encoding="utf-8"))["keep_preset"], "aggressive"
        )


class ServiceHeaderTest(unittest.TestCase):
    """网关必需头跟着 `service` 走：选了才有，没选一个都不加。"""

    def test_opencode_service_brings_its_session_header(self):
        settings = load(
            env={
                "GRADUS_SERVICE": "opencode-go",
                "GRADUS_MODEL": "deepseek-v4.1-flash",
                "GRADUS_API_KEY": "k",
            }
        )

        self.assertEqual(settings.headers, {"x-opencode-session": "{run}"})
        # 这不是用户写的，所以显式那一份仍然是空的
        self.assertEqual(settings.explicit_headers, {})

    def test_other_services_get_no_extra_headers(self):
        for service, model in (
            ("kimi-compat", "kimi-k3"),
            ("deepseek", "deepseek-chat"),
            ("anthropic", "claude"),
        ):
            with self.subTest(service=service):
                settings = load(
                    env={
                        "GRADUS_SERVICE": service,
                        "GRADUS_MODEL": model,
                        "GRADUS_API_KEY": "k",
                    }
                )
                self.assertEqual(settings.headers, {})

    def test_explicit_header_overrides_the_service_default(self):
        settings = load(
            env={
                "GRADUS_SERVICE": "opencode-go",
                "GRADUS_MODEL": "deepseek-v4.1-flash",
                "GRADUS_API_KEY": "k",
                "GRADUS_HEADERS": "x-opencode-session=my-own-id",
            }
        )

        self.assertEqual(settings.headers, {"x-opencode-session": "my-own-id"})
        self.assertEqual(settings.explicit_headers, {"x-opencode-session": "my-own-id"})

    def test_switching_models_keeps_headers_in_step_with_the_service(self):
        path = Path(tempfile.mkdtemp()) / "config.json"
        path.write_text(
            json.dumps(
                {
                    "service": "opencode-go",
                    "model": "deepseek-v4.1-flash",
                    "api_key": "k",
                    "models": [
                        {
                            "name": "go",
                            "service": "opencode-go",
                            "model": "deepseek-v4.1-flash",
                        },
                        {"name": "kimi", "service": "kimi-compat", "model": "kimi-k3"},
                    ],
                }
            ),
            encoding="utf-8",
        )
        settings = load(config=path)

        kimi = with_choice(settings, settings.models[1])
        back = with_choice(kimi, settings.models[0])

        self.assertEqual(settings.headers, {"x-opencode-session": "{run}"})
        self.assertEqual(kimi.headers, {})
        self.assertEqual(back.headers, {"x-opencode-session": "{run}"})

    def test_ui_shaped_save_keeps_keys_and_capabilities(self):
        """前端只提交 name / service / model / api_key：其余字段要原样留住。"""
        path = Path(tempfile.mkdtemp()) / "config.json"
        path.write_text(
            json.dumps(
                {
                    "models": [
                        {
                            "name": "go",
                            "service": "opencode-go",
                            "model": "deepseek-v4.1-flash",
                            "api_key": "sk-entry",
                            "context_window": 200_000,
                        }
                    ],
                    "active": "go",
                }
            ),
            encoding="utf-8",
        )

        save_models(
            path,
            [
                {
                    "name": "go",
                    "service": "opencode-go",
                    "model": "deepseek-v4.1-flash",
                    "api_key": "",
                }
            ],
        )

        payload = json.loads(path.read_text(encoding="utf-8"))
        entry = payload["models"][0]
        self.assertEqual(entry["api_key"], "sk-entry")
        self.assertEqual(entry["context_window"], 200_000)


class ContextDetailConfigTest(unittest.TestCase):
    """上下文里四个细节上限：不填走常量，填了要校验。"""

    KEYS = (
        ("summary_layers", "GRADUS_SUMMARY_LAYERS"),
        ("summary_tokens", "GRADUS_SUMMARY_TOKENS"),
        ("recall_tokens", "GRADUS_RECALL_TOKENS"),
        ("tool_output_chars", "GRADUS_OUTPUT_CHARS"),
    )

    def test_defaults_to_none(self):
        settings = load(env=FULL_ENV)

        for field, _ in self.KEYS:
            with self.subTest(field=field):
                self.assertIsNone(getattr(settings, field))

    def test_reads_overrides(self):
        settings = load(
            env=dict(
                FULL_ENV,
                GRADUS_SUMMARY_LAYERS="2",
                GRADUS_SUMMARY_TOKENS="1200",
                GRADUS_RECALL_TOKENS="8000",
                GRADUS_OUTPUT_CHARS="12000",
            )
        )

        self.assertEqual(settings.summary_layers, 2)
        self.assertEqual(settings.summary_tokens, 1_200)
        self.assertEqual(settings.recall_tokens, 8_000)
        self.assertEqual(settings.tool_output_chars, 12_000)

    def test_rejects_non_positive_override(self):
        for _, name in self.KEYS:
            with self.subTest(name=name):
                with self.assertRaises(ConfigError):
                    load(env=dict(FULL_ENV, **{name: "0"}))
                with self.assertRaises(ConfigError):
                    load(env=dict(FULL_ENV, **{name: "-1"}))

    def test_rejects_non_numeric_override(self):
        for _, name in self.KEYS:
            with self.subTest(name=name):
                with self.assertRaises(ConfigError):
                    load(env=dict(FULL_ENV, **{name: "lots"}))

    def test_env_file_feeds_the_same_keys(self):
        path = Path(tempfile.mkdtemp()) / ".env"
        path.write_text(
            "GRADUS_SUMMARY_LAYERS=4\nGRADUS_OUTPUT_CHARS=5000\n", encoding="utf-8"
        )

        with patch.dict("os.environ", FULL_ENV, clear=True):
            envfile.load_env_file(path)
            settings = load()

        self.assertEqual(settings.summary_layers, 4)
        self.assertEqual(settings.tool_output_chars, 5_000)


class ApprovalModeConfigTest(unittest.TestCase):
    def test_default_is_ask(self):
        self.assertEqual(load(env=FULL_ENV).approval_mode, "ask")

    def test_accepts_supported_modes(self):
        for mode in ("ask", "auto", "read-only"):
            with self.subTest(mode=mode):
                settings = load(env=dict(FULL_ENV, GRADUS_APPROVAL_MODE=mode))
                self.assertEqual(settings.approval_mode, mode)

    def test_rejects_unknown_mode(self):
        with self.assertRaises(ConfigError):
            load(env=dict(FULL_ENV, GRADUS_APPROVAL_MODE="sometimes"))


class MemoryConfigTest(unittest.TestCase):
    def test_memory_is_opt_in_with_safe_defaults(self):
        settings = load(env=FULL_ENV)

        self.assertFalse(settings.memory_enabled)
        self.assertTrue(settings.memory_recall_enabled)
        self.assertEqual(settings.memory_proactive, "ask")
        self.assertEqual(settings.memory_pinned_budget_chars, 2_000)
        self.assertEqual(settings.memory_recall_limit, 4)
        self.assertEqual(settings.memory_recall_max_chars, 2_400)
        self.assertEqual(settings.memory_bootstrap_tokens, 0)
        self.assertEqual(settings.memory_search_limit, 8)
        self.assertEqual(settings.memory_excerpt_chars, 600)
        self.assertEqual(settings.memory_read_chars, 4_000)
        self.assertIsNone(settings.memory_bootstrap_ratio)
        self.assertIsNone(settings.memory_bootstrap_min)
        self.assertIsNone(settings.memory_bootstrap_max)

    def test_memory_env_values_are_parsed(self):
        settings = load(
            env=dict(
                FULL_ENV,
                GRADUS_MEMORY="1",
                GRADUS_MEMORY_RECALL="false",
                GRADUS_MEMORY_PROACTIVE="auto",
                GRADUS_MEMORY_PINNED_CHARS="3000",
                GRADUS_MEMORY_RECALL_LIMIT="6",
                GRADUS_MEMORY_RECALL_CHARS="5000",
                GRADUS_MEMORY_BOOTSTRAP_TOKENS="1200",
                GRADUS_MEMORY_SEARCH_LIMIT="7",
                GRADUS_MEMORY_EXCERPT_CHARS="700",
                GRADUS_MEMORY_READ_CHARS="6000",
                GRADUS_MEMORY_BOOTSTRAP_RATIO="0.01",
                GRADUS_MEMORY_BOOTSTRAP_MIN="500",
                GRADUS_MEMORY_BOOTSTRAP_MAX="2000",
            )
        )

        self.assertTrue(settings.memory_enabled)
        self.assertFalse(settings.memory_recall_enabled)
        self.assertEqual(settings.memory_proactive, "auto")
        self.assertEqual(settings.memory_pinned_budget_chars, 3_000)
        self.assertEqual(settings.memory_recall_limit, 6)
        self.assertEqual(settings.memory_recall_max_chars, 5_000)
        self.assertEqual(settings.memory_bootstrap_tokens, 1_200)
        self.assertEqual(settings.memory_search_limit, 7)
        self.assertEqual(settings.memory_excerpt_chars, 700)
        self.assertEqual(settings.memory_read_chars, 6_000)
        self.assertEqual(settings.memory_bootstrap_ratio, 0.01)
        self.assertEqual(settings.memory_bootstrap_min, 500)
        self.assertEqual(settings.memory_bootstrap_max, 2_000)

    def test_memory_mode_and_sizes_are_validated(self):
        with self.assertRaises(ConfigError):
            load(env=dict(FULL_ENV, GRADUS_MEMORY_PROACTIVE="sometimes"))
        for name in (
            "GRADUS_MEMORY_PINNED_CHARS",
            "GRADUS_MEMORY_RECALL_LIMIT",
            "GRADUS_MEMORY_RECALL_CHARS",
            "GRADUS_MEMORY_SEARCH_LIMIT",
            "GRADUS_MEMORY_EXCERPT_CHARS",
            "GRADUS_MEMORY_READ_CHARS",
        ):
            with self.subTest(name=name):
                with self.assertRaises(ConfigError):
                    load(env=dict(FULL_ENV, **{name: "0"}))
        with self.assertRaises(ConfigError):
            load(env=dict(FULL_ENV, GRADUS_MEMORY_BOOTSTRAP_TOKENS="-1"))
        allowed = load(env=dict(FULL_ENV, GRADUS_MEMORY_BOOTSTRAP_TOKENS="0"))
        self.assertEqual(allowed.memory_bootstrap_tokens, 0)

    def test_memory_flags_accept_json_booleans(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "config.json"
            path.write_text(
                json.dumps(
                    {
                        "provider": "openai_compat",
                        "model": "deepseek-chat",
                        "base_url": "https://api.deepseek.com/v1",
                        "api_key": "sk-test",
                        "memory_enabled": True,
                        "memory_recall_enabled": False,
                    }
                ),
                encoding="utf-8",
            )
            with patch.dict("os.environ", {}, clear=True):
                settings = load(env={}, config=path)

        self.assertTrue(settings.memory_enabled)
        self.assertFalse(settings.memory_recall_enabled)

_default_path_patch = None
_original_gradus_home = config.gradus_home


def setUpModule() -> None:
    """把默认配置路径指到不存在的文件，避免读到开发机上的 ~/.gradus/config.json。"""
    global _default_path_patch
    _default_path_patch = patch.object(
        config, "gradus_home", lambda: Path("missing-gradus-home")
    )
    _default_path_patch.start()


def tearDownModule() -> None:
    if _default_path_patch is not None:
        _default_path_patch.stop()


class LoadTest(unittest.TestCase):
    def test_builds_spec_from_env(self):
        settings = load(env=FULL_ENV)

        self.assertEqual(
            settings.spec,
            ModelSpec(
                provider="openai_compat",
                model="deepseek-chat",
                base_url="https://api.deepseek.com/v1",
                context_window=DEFAULT_CONTEXT_WINDOW,
                max_output_tokens=DEFAULT_MAX_OUTPUT_TOKENS,
            ),
        )
        self.assertEqual(settings.api_key, "sk-test")

    def test_missing_required_names_variable(self):
        cases = [
            ("GRADUS_PROVIDER", {}),
            ("GRADUS_MODEL", {"GRADUS_PROVIDER": "anthropic"}),
            (
                "GRADUS_BASE_URL",
                {"GRADUS_PROVIDER": "anthropic", "GRADUS_MODEL": "claude"},
            ),
        ]

        for name, env in cases:
            with self.subTest(name=name), patch.dict("os.environ", {}, clear=True):
                with self.assertRaises(ConfigError) as ctx:
                    load(env=env)
                self.assertIn(name, str(ctx.exception))

    def test_fake_provider_is_rejected(self):
        env = dict(FULL_ENV, GRADUS_PROVIDER="fake")

        with self.assertRaises(ConfigError) as ctx:
            load(env=env)

        self.assertIn("GRADUS_PROVIDER", str(ctx.exception))
        self.assertIn("fake", str(ctx.exception))

    def test_injected_env_overrides_and_falls_back(self):
        with patch.dict(
            "os.environ",
            {"GRADUS_MODEL": "from-os", "GRADUS_API_KEY": "sk-os"},
            clear=True,
        ):
            settings = load(
                env={
                    "GRADUS_PROVIDER": "anthropic",
                    "GRADUS_MODEL": "from-injected",
                    "GRADUS_BASE_URL": "https://api.anthropic.com",
                }
            )

        self.assertEqual(settings.spec.model, "from-injected")
        self.assertEqual(settings.api_key, "sk-os")

    def test_api_key_defaults_to_empty(self):
        env = dict(FULL_ENV)
        env.pop("GRADUS_API_KEY")

        with patch.dict("os.environ", {}, clear=True):
            settings = load(env=env)

        self.assertEqual(settings.api_key, "")

    def test_windows_are_configurable(self):
        settings = load(
            env=dict(
                FULL_ENV,
                GRADUS_CONTEXT_WINDOW="65536",
                GRADUS_MAX_OUTPUT_TOKENS="4096",
            )
        )

        self.assertEqual(settings.spec.context_window, 65_536)
        self.assertEqual(settings.spec.max_output_tokens, 4_096)

    def test_invalid_window_names_variable(self):
        for name in ("GRADUS_CONTEXT_WINDOW", "GRADUS_MAX_OUTPUT_TOKENS"):
            for raw in ("abc", "0", "-1", ""):
                with self.subTest(name=name, raw=raw):
                    with self.assertRaises(ConfigError) as ctx:
                        load(env=dict(FULL_ENV, **{name: raw}))
                    self.assertIn(name, str(ctx.exception))

    def test_api_key_is_stripped(self):
        settings = load(env=dict(FULL_ENV, GRADUS_API_KEY="  sk-test  "))

        self.assertEqual(settings.api_key, "sk-test")

    def test_base_url_requires_http_scheme(self):
        with self.assertRaises(ConfigError) as ctx:
            load(env=dict(FULL_ENV, GRADUS_BASE_URL="api.deepseek.com"))

        self.assertIn("GRADUS_BASE_URL", str(ctx.exception))
        self.assertIn("http", str(ctx.exception))

    def test_overrides_win_over_env_and_os_environ(self):
        with patch.dict("os.environ", {"GRADUS_MODEL": "from-os"}, clear=True):
            settings = load(
                env=dict(FULL_ENV, GRADUS_MODEL="from-env"),
                overrides={"GRADUS_MODEL": "from-override"},
            )

        self.assertEqual(settings.spec.model, "from-override")

    def test_repr_hides_api_key(self):
        settings = load(env=FULL_ENV)

        self.assertNotIn("sk-test", repr(settings))


class EnvFileTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.path = Path(self._tmp.name) / ".env"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_file_overrides_existing_env(self):
        self.path.write_text("GRADUS_MODEL=from-file\nGRADUS_API_KEY=sk-file\n", encoding="utf-8")

        with patch.dict("os.environ", {"GRADUS_MODEL": "from-os"}, clear=True):
            envfile.load_env_file(self.path)
            self.assertEqual(os.environ["GRADUS_MODEL"], "from-file")
            self.assertEqual(os.environ["GRADUS_API_KEY"], "sk-file")

    def test_blank_values_are_skipped(self):
        self.path.write_text("GRADUS_MODEL=\n", encoding="utf-8")

        with patch.dict("os.environ", {"GRADUS_MODEL": "from-os"}, clear=True):
            envfile.load_env_file(self.path)
            self.assertEqual(os.environ["GRADUS_MODEL"], "from-os")

    def test_ignores_comments_blanks_and_junk(self):
        self.path.write_text(
            "# comment\n\nnot-a-pair\nexport GRADUS_PROVIDER=anthropic\n",
            encoding="utf-8",
        )

        with patch.dict("os.environ", {}, clear=True):
            envfile.load_env_file(self.path)
            self.assertEqual(os.environ["GRADUS_PROVIDER"], "anthropic")
            self.assertNotIn("not-a-pair", os.environ)

    def test_strips_matching_quotes(self):
        self.path.write_text(
            "A='single value'\nB=\"double value\"\nC=plain\n", encoding="utf-8"
        )

        with patch.dict("os.environ", {}, clear=True):
            envfile.load_env_file(self.path)
            self.assertEqual(os.environ["A"], "single value")
            self.assertEqual(os.environ["B"], "double value")
            self.assertEqual(os.environ["C"], "plain")

    def test_missing_file_is_noop(self):
        with patch.dict("os.environ", {}, clear=True):
            before = dict(os.environ)
            envfile.load_env_file(self.path)
            self.assertEqual(dict(os.environ), before)


class ConfigFileTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _write(self, payload, name: str = "config.json") -> Path:
        path = self.folder / name
        path.write_text(json.dumps(payload), encoding="utf-8")
        return path

    def test_reads_every_field_from_file(self):
        path = self._write(
            {
                "provider": "anthropic",
                "model": "claude-test",
                "base_url": "https://api.anthropic.com",
                "api_key": "sk-file",
                "context_window": 65536,
                "max_output_tokens": 4096,
            }
        )

        with patch.dict("os.environ", {}, clear=True):
            settings = load(config=path)

        self.assertEqual(settings.spec.provider, "anthropic")
        self.assertEqual(settings.spec.model, "claude-test")
        self.assertEqual(settings.api_key, "sk-file")
        self.assertEqual(settings.spec.context_window, 65_536)
        self.assertEqual(settings.spec.max_output_tokens, 4_096)

    def test_env_overrides_file_but_file_fills_gaps(self):
        path = self._write(
            {
                "provider": "anthropic",
                "model": "from-file",
                "base_url": "https://api.anthropic.com",
                "api_key": "sk-file",
            }
        )

        with patch.dict("os.environ", {"GRADUS_MODEL": "from-os"}, clear=True):
            settings = load(config=path)

        self.assertEqual(settings.spec.model, "from-os")
        self.assertEqual(settings.api_key, "sk-file")

    def test_overrides_beat_both(self):
        path = self._write(
            {
                "provider": "anthropic",
                "model": "from-file",
                "base_url": "https://api.anthropic.com",
            }
        )

        with patch.dict("os.environ", {"GRADUS_MODEL": "from-os"}, clear=True):
            settings = load(
                config=path,
                env={"GRADUS_MODEL": "from-env"},
                overrides={"GRADUS_MODEL": "from-flag"},
            )

        self.assertEqual(settings.spec.model, "from-flag")

    def test_missing_default_file_is_fine(self):
        with patch.dict("os.environ", {}, clear=True):
            settings = load(env=FULL_ENV)

        self.assertEqual(settings.spec.model, "deepseek-chat")

    def test_explicit_missing_file_errors(self):
        with self.assertRaises(ConfigError) as ctx:
            load(config=self.folder / "none.json")

        self.assertIn("不存在", str(ctx.exception))

    def test_invalid_json_errors(self):
        path = self.folder / "bad.json"
        path.write_text("{not json", encoding="utf-8")

        with self.assertRaises(ConfigError) as ctx:
            load(config=path)

        self.assertIn("JSON", str(ctx.exception))

    def test_unknown_field_errors(self):
        path = self._write({"provider": "anthropic", "temperature": 0.5})

        with self.assertRaises(ConfigError) as ctx:
            load(config=path)

        self.assertIn("temperature", str(ctx.exception))

    def test_bool_and_object_values_are_rejected(self):
        for value in (True, {"a": 1}, [1]):
            with self.subTest(value=value):
                path = self._write({"provider": "anthropic", "model": value})
                with self.assertRaises(ConfigError):
                    load(config=path)

    def test_expands_environment_variable(self):
        path = self._write(
            {
                "provider": "anthropic",
                "model": "claude-test",
                "base_url": "https://api.anthropic.com",
                "api_key": "${MY_KEY}",
            }
        )

        with patch.dict("os.environ", {"MY_KEY": "sk-real"}, clear=True):
            settings = load(config=path)

        self.assertEqual(settings.api_key, "sk-real")

    def test_missing_expansion_variable_errors(self):
        path = self._write(
            {
                "provider": "anthropic",
                "model": "claude-test",
                "base_url": "https://api.anthropic.com",
                "api_key": "${NOT_SET_ANYWHERE}",
            }
        )

        with patch.dict("os.environ", {}, clear=True):
            with self.assertRaises(ConfigError) as ctx:
                load(config=path)

        self.assertIn("NOT_SET_ANYWHERE", str(ctx.exception))

    def test_service_field_fills_provider_and_base_url(self):
        path = self._write({"service": "kimi-compat", "model": "kimi-k2"})

        with patch.dict("os.environ", {}, clear=True):
            settings = load(config=path)

        self.assertEqual(settings.spec.provider, "openai_compat")
        self.assertEqual(settings.spec.base_url, "https://api.moonshot.cn/v1")

    def test_file_still_validates_fields(self):
        path = self._write(
            {
                "provider": "nope",
                "model": "claude-test",
                "base_url": "not-a-url",
            }
        )

        with self.assertRaises(ConfigError):
            load(config=path)

    def test_models_array_is_parsed(self):
        path = self._write(
            {
                "service": "kimi-compat",
                "model": "kimi-k2.7-code",
                "api_key": "sk-file",
                "models": [
                    {"name": "Kimi Chat", "service": "kimi-compat", "model": "kimi-k2.7-code"},
                    {
                        "service": "kimi-anthropic",
                        "model": "kimi-k2.7-code",
                        "api_key": "${OTHER_KEY}",
                    },
                ],
            }
        )

        with patch.dict("os.environ", {"OTHER_KEY": "sk-other"}, clear=True):
            settings = load(config=path)

        self.assertEqual(len(settings.models), 2)
        chat, messages = settings.models
        self.assertEqual(chat.name, "Kimi Chat")
        self.assertEqual(chat.spec.provider, "openai_compat")
        self.assertIsNone(chat.api_key)
        # 没写 name 时用「模型 · 协议」兜底
        self.assertEqual(messages.name, "kimi-k2.7-code · anthropic")
        self.assertEqual(messages.spec.base_url, "https://api.moonshot.cn/anthropic")
        self.assertEqual(messages.api_key, "sk-other")

    def test_with_choice_keeps_current_key_when_choice_has_none(self):
        path = self._write(
            {
                "service": "kimi-compat",
                "model": "kimi-k2.7-code",
                "api_key": "sk-file",
                "models": [{"service": "kimi-anthropic", "model": "kimi-k2.7-code"}],
            }
        )

        with patch.dict("os.environ", {}, clear=True):
            settings = load(config=path)
        switched = with_choice(settings, settings.models[0])

        self.assertEqual(switched.spec.provider, "anthropic")
        self.assertEqual(switched.api_key, "sk-file")
        # 原对象不可变，切完还能切回去
        self.assertEqual(settings.spec.provider, "openai_compat")

    def test_models_entry_needs_resolvable_endpoint(self):
        path = self._write(
            {"service": "kimi-compat", "model": "m", "models": [{"model": "x"}]}
        )

        with patch.dict("os.environ", {}, clear=True):
            with self.assertRaises(ConfigError) as ctx:
                load(config=path)

        self.assertIn("models[0]", str(ctx.exception))

    def test_models_unknown_field_errors(self):
        path = self._write(
            {
                "service": "kimi-compat",
                "model": "m",
                "models": [{"service": "kimi-compat", "model": "x", "temperature": 1}],
            }
        )

        with patch.dict("os.environ", {}, clear=True):
            with self.assertRaises(ConfigError) as ctx:
                load(config=path)

        self.assertIn("temperature", str(ctx.exception))

    def test_save_models_preserves_other_fields_and_keys(self):
        path = self._write(
            {
                "service": "kimi-compat",
                "model": "kimi-k2.7-code",
                "api_key": "sk-global",
                "models": [
                    {
                        "name": "old",
                        "service": "kimi-compat",
                        "model": "kimi-k2.7-code",
                        "api_key": "sk-old",
                    }
                ],
            }
        )

        save_models(
            path,
            [
                # 空 key 表示沿用原文件同位置的值
                {"name": "改名后", "service": "kimi-compat", "model": "kimi-k2.7-code"},
                {"name": "DeepSeek", "service": "deepseek", "model": "deepseek-chat"},
            ],
        )

        payload = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(payload["service"], "kimi-compat")
        self.assertEqual(payload["api_key"], "sk-global")
        self.assertEqual(payload["models"][0]["name"], "改名后")
        self.assertEqual(payload["models"][0]["api_key"], "sk-old")
        self.assertNotIn("api_key", payload["models"][1])

        with patch.dict("os.environ", {}, clear=True):
            settings = load(config=path)

        self.assertEqual(len(settings.models), 2)
        self.assertEqual(
            [choice.spec.provider for choice in settings.models],
            ["openai_compat", "openai_compat"],
        )
        self.assertEqual(settings.models[1].api_key, None)

    def test_save_models_keeps_file_when_entry_is_invalid(self):
        path = self._write({"service": "kimi-compat", "model": "m", "models": []})
        before = path.read_text(encoding="utf-8")

        with self.assertRaises(ConfigError):
            save_models(path, [{"name": "坏行", "model": "x"}])

        self.assertEqual(path.read_text(encoding="utf-8"), before)
        self.assertFalse(path.with_name(path.name + ".tmp").exists())

    def test_active_choice_is_applied_on_load(self):
        path = self._write(
            {
                "service": "kimi-compat",
                "model": "kimi-k2.7-code",
                "api_key": "sk-file",
                "models": [
                    {"name": "Kimi Chat", "service": "kimi-compat", "model": "kimi-k2.7-code"},
                    {"name": "Alt", "service": "kimi-anthropic", "model": "kimi-k2.7-code"},
                ],
                "active": "Alt",
            }
        )

        with patch.dict("os.environ", {}, clear=True):
            settings = with_active(load(config=path))

        self.assertEqual(settings.active, "Alt")
        self.assertEqual(settings.spec.provider, "anthropic")

    def test_active_name_gone_keeps_top_level_model(self):
        path = self._write(
            {
                "service": "kimi-compat",
                "model": "kimi-k2.7-code",
                "models": [{"name": "Alt", "service": "kimi-anthropic", "model": "m"}],
                "active": "被删掉的名字",
            }
        )

        with patch.dict("os.environ", {}, clear=True):
            settings = with_active(load(config=path))

        self.assertEqual(settings.spec.provider, "openai_compat")

    def test_with_choice_records_active_name(self):
        path = self._write(
            {
                "service": "kimi-compat",
                "model": "kimi-k2.7-code",
                "models": [{"name": "Alt", "service": "kimi-anthropic", "model": "m"}],
            }
        )

        with patch.dict("os.environ", {}, clear=True):
            settings = load(config=path)

        self.assertEqual(with_choice(settings, settings.models[0]).active, "Alt")

    def test_save_active_round_trips_and_clears(self):
        path = self._write(
            {
                "service": "kimi-compat",
                "model": "kimi-k2.7-code",
                "models": [{"name": "Alt", "service": "kimi-compat", "model": "m"}],
            }
        )

        save_active(path, "Alt")
        with patch.dict("os.environ", {}, clear=True):
            self.assertEqual(load(config=path).active, "Alt")

        save_active(path, None)
        with patch.dict("os.environ", {}, clear=True):
            self.assertIsNone(load(config=path).active)
        # 其它字段原样保留
        self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["model"], "kimi-k2.7-code")

    def test_save_models_drops_stale_active(self):
        path = self._write(
            {
                "service": "kimi-compat",
                "model": "kimi-k2.7-code",
                "models": [{"name": "Alt", "service": "kimi-compat", "model": "m"}],
                "active": "Alt",
            }
        )

        save_models(path, [{"name": "别的", "service": "kimi-compat", "model": "m2"}])

        payload = json.loads(path.read_text(encoding="utf-8"))
        self.assertNotIn("active", payload)
        # 新加的候选不是被删掉的旧选择，不该被当成 active
        with patch.dict("os.environ", {}, clear=True):
            self.assertIsNone(load(config=path).active)

    def test_active_must_be_string(self):
        path = self._write({"service": "kimi-compat", "model": "m", "active": 1})

        with patch.dict("os.environ", {}, clear=True):
            with self.assertRaises(ConfigError) as ctx:
                load(config=path)

        self.assertIn("active", str(ctx.exception))


class ServiceTest(unittest.TestCase):
    def test_service_fills_provider_and_base_url(self):
        with patch.dict("os.environ", {}, clear=True):
            settings = load(env={"GRADUS_SERVICE": "deepseek", "GRADUS_MODEL": "chat"})

        self.assertEqual(settings.spec.provider, "openai_compat")
        self.assertEqual(settings.spec.base_url, "https://api.deepseek.com")

    def test_explicit_base_url_wins_over_service(self):
        with patch.dict("os.environ", {}, clear=True):
            settings = load(
                env={
                    "GRADUS_SERVICE": "deepseek",
                    "GRADUS_MODEL": "chat",
                    "GRADUS_BASE_URL": "https://proxy.test/v1",
                }
            )

        self.assertEqual(settings.spec.base_url, "https://proxy.test/v1")

    def test_service_conflicting_with_provider_errors(self):
        with patch.dict("os.environ", {}, clear=True):
            with self.assertRaises(ConfigError) as ctx:
                load(
                    env={
                        "GRADUS_SERVICE": "deepseek",
                        "GRADUS_PROVIDER": "anthropic",
                        "GRADUS_MODEL": "chat",
                    }
                )

        self.assertIn("GRADUS_SERVICE", str(ctx.exception))

    def test_unknown_service_errors_with_choices(self):
        with patch.dict("os.environ", {}, clear=True):
            with self.assertRaises(ConfigError) as ctx:
                load(env={"GRADUS_SERVICE": "nope", "GRADUS_MODEL": "chat"})

        self.assertIn("deepseek", str(ctx.exception))


class SandboxConfigTest(unittest.TestCase):
    def test_defaults_are_auto_with_network_off(self):
        with patch.dict("os.environ", {}, clear=True):
            settings = load(env=FULL_ENV)

        self.assertEqual(settings.sandbox, "auto")
        self.assertFalse(settings.sandbox_network)
        self.assertEqual(settings.sandbox_image, "python:3.13-slim")

    def test_env_overrides_sandbox_fields(self):
        env = {
            **FULL_ENV,
            "GRADUS_SANDBOX": "docker",
            "GRADUS_SANDBOX_IMAGE": "my-image:1",
            "GRADUS_SANDBOX_NETWORK": "yes",
        }

        with patch.dict("os.environ", {}, clear=True):
            settings = load(env=env)

        self.assertEqual(settings.sandbox, "docker")
        self.assertEqual(settings.sandbox_image, "my-image:1")
        self.assertTrue(settings.sandbox_network)

    def test_unknown_backend_errors(self):
        with patch.dict("os.environ", {}, clear=True):
            with self.assertRaises(ConfigError) as ctx:
                load(env={**FULL_ENV, "GRADUS_SANDBOX": "nsjail"})

        self.assertIn("GRADUS_SANDBOX", str(ctx.exception))

    def test_bad_network_flag_errors(self):
        with patch.dict("os.environ", {}, clear=True):
            with self.assertRaises(ConfigError) as ctx:
                load(env={**FULL_ENV, "GRADUS_SANDBOX_NETWORK": "maybe"})

        self.assertIn("GRADUS_SANDBOX_NETWORK", str(ctx.exception))

    def test_file_field_is_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text(
                json.dumps(
                    {
                        "service": "deepseek",
                        "model": "chat",
                        "sandbox": "docker",
                        "sandbox_network": 1,
                    }
                ),
                encoding="utf-8",
            )

            with patch.dict("os.environ", {}, clear=True):
                settings = load(config=path)

        self.assertEqual(settings.sandbox, "docker")
        self.assertTrue(settings.sandbox_network)


if __name__ == "__main__":
    unittest.main()
class MaxTurnsTest(unittest.TestCase):
    """轮数上限：默认 20，可用 GRADUS_MAX_TURNS 调大（长任务必需）。"""

    def test_default_is_twenty(self):
        self.assertEqual(load(env=dict(FULL_ENV)).max_turns, 20)

    def test_env_override(self):
        settings = load(env=dict(FULL_ENV, GRADUS_MAX_TURNS="60"))

        self.assertEqual(settings.max_turns, 60)

    def test_rejects_non_positive(self):
        for bad in ("0", "-1", "abc"):
            with self.assertRaises(ConfigError):
                load(env=dict(FULL_ENV, GRADUS_MAX_TURNS=bad))


class GradusHomeTest(unittest.TestCase):
    def test_override_isolates_default_config_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            with (
                patch.object(config, "gradus_home", _original_gradus_home),
                patch.dict(os.environ, {"GRADUS_HOME": str(root)}),
            ):
                self.assertEqual(config.gradus_home(), root)
                self.assertEqual(config.default_config_path(), root / "config.json")
