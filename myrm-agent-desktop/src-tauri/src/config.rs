//! 系统配置管理模块
//!
//! 负责读取、保存和管理 Tauri 桌面端 SystemConfig（端口、托盘、快捷键等）。
//! 配置文件存储在 `system_config.json`。
//!
//! ⚠️ 自更新提示：一旦本模块有任何变化，请更新 I/O/P 注释。
//!
//! [INPUT]
//! - Tauri AppHandle（应用配置目录路径）
//! - 磁盘上的 system_config.json（持久化配置）
//! - utils::data_dir (POS: 数据根目录解析，决定传给后端的 MYRM_DATA_DIR)
//!
//! [OUTPUT]
//! - SystemConfig（端口、托盘、快捷键、WebUI 远程接入等）
//! - BackendConfig（Python FastAPI 启动参数；Desktop 固定 :8080）
//! - FrontendConfig（进程内 Rust 静态前端服务：固定回环 :13000）
//!
//! [POS]
//! 配置管理的唯一入口。负责 Sidecar 进程配置的加载、保存与默认值生成。

use serde::{Deserialize, Serialize};
use std::fs;
use std::path::PathBuf;
use tauri::{AppHandle, Manager};

/// 系统配置结构
#[derive(Serialize, Deserialize, Clone, Debug)]
#[serde(rename_all = "camelCase")]
pub struct SystemConfig {
    /// 是否启用 WebUI 模式
    #[serde(rename = "enableWebUIMode")]
    pub enable_webui_mode: bool,

    /// 是否允许远程访问
    pub enable_remote_access: bool,

    /// WebUI 前端服务端口（Next.js Server）
    pub webui_port: u16,

    /// API 后端服务端口（Python FastAPI）
    pub api_port: u16,

    /// 是否需要密码（远程访问时强制开启）
    pub require_password: bool,

    /// 关闭窗口时隐藏到托盘（而不是直接退出）
    #[serde(default = "default_close_to_tray")]
    pub close_to_tray: bool,

    /// 开机自动启动（登录后后台运行，仅显示托盘图标）
    #[serde(default = "default_auto_launch_at_login")]
    pub auto_launch_at_login: bool,

    /// 配置文件版本（用于未来迁移）
    pub config_version: u8,

    /// 全局唤醒快捷键
    #[serde(default = "default_global_shortcut")]
    pub global_shortcut: String,

    /// Appshot 截屏快捷键（按下后截取当前屏幕+提取窗口文本发送到 Agent 对话）
    #[serde(default = "default_appshot_shortcut")]
    pub appshot_shortcut: String,

    /// 是否启用 Locked Use（Computer Use 锁屏操作能力），默认关闭
    #[serde(default)]
    pub locked_use_enabled: bool,

    /// 是否启用工位防窥帷幕（锁屏时自动全屏遮蔽 + 截图通道排除），默认关闭
    #[serde(default)]
    pub privacy_curtain_enabled: bool,

    /// Appshot 截屏隐私黑名单：前台应用名命中时跳过截图，防止敏感应用内容被发往云端 LLM
    #[serde(default = "default_appshot_excluded_apps")]
    pub appshot_excluded_apps: Vec<String>,

    /// 语音 Push-to-Talk 全局快捷键：按住录音，松开发送给 Agent
    #[serde(default = "default_voice_ptt_shortcut")]
    pub voice_ptt_shortcut: String,

    /// Inline Input 全局快捷键：在任意应用中唤起轻量 FlowPad，AI 结果可一键粘贴回原应用
    #[serde(default = "default_inline_input_shortcut")]
    pub inline_input_shortcut: String,

    /// 自定义数据存储目录（为 None 时 Server 使用默认 ~/.myrm）
    #[serde(default)]
    pub custom_data_dir: Option<String>,
}

fn default_close_to_tray() -> bool {
    true
}

fn default_auto_launch_at_login() -> bool {
    true
}

fn default_global_shortcut() -> String {
    "Option+Space".to_string()
}

fn default_appshot_shortcut() -> String {
    "CommandOrControl+Shift+A".to_string()
}

fn default_appshot_excluded_apps() -> Vec<String> {
    vec![
        "微信".to_string(),
        "WeChat".to_string(),
        "1Password".to_string(),
        "Bitwarden".to_string(),
        "KeePassXC".to_string(),
        "LastPass".to_string(),
    ]
}

fn default_voice_ptt_shortcut() -> String {
    "CommandOrControl+Shift+V".to_string()
}

fn default_inline_input_shortcut() -> String {
    "Option+I".to_string()
}

impl Default for SystemConfig {
    fn default() -> Self {
        Self {
            enable_webui_mode: false,
            enable_remote_access: false,
            webui_port: 3000,
            api_port: 25808,
            require_password: true,
            close_to_tray: true,
            auto_launch_at_login: true,
            config_version: 1,
            global_shortcut: "Option+Space".to_string(),
            appshot_shortcut: "CommandOrControl+Shift+A".to_string(),
            locked_use_enabled: false,
            privacy_curtain_enabled: false,
            appshot_excluded_apps: default_appshot_excluded_apps(),
            voice_ptt_shortcut: default_voice_ptt_shortcut(),
            inline_input_shortcut: default_inline_input_shortcut(),
            custom_data_dir: None,
        }
    }
}

/// 桌面内置 Next 的固定端口：与本机开发栈的 3000 隔离，避免 WebView 加载到别人的服务。
pub const DESKTOP_FRONTEND_PORT: u16 = 13000;

/// 后端启动配置
#[derive(Clone, Debug)]
pub struct BackendConfig {
    pub port: u16,
    pub host: String,
    pub webui_mode: bool,
    pub remote_mode: bool,
    pub custom_data_dir: Option<String>,
}

impl BackendConfig {
    /// 从系统配置创建后端配置。
    ///
    /// 桌面端自带的前端是构建期固定代理到后端端口的 Next standalone，所以后端端口必须与
    /// 构建该前端时使用的 `API_PORT` 一致。发布构建固定 8080；开发者机器上同时还有本地 WebUI
    /// 与 dev 栈（同样用 8080 + `~/.myrm`），两者会在端口和数据库上互相踩，因此允许用
    /// `MYRM_DESKTOP_API_PORT` 在**构建和运行两侧**同时覆盖（`build-frontend.sh` 会把同一个值
    /// 传给 `next build` 的 `API_PORT`），默认值保持 8080 不变。
    pub fn from_system_config(config: &SystemConfig) -> Self {
        let port = std::env::var("MYRM_DESKTOP_API_PORT")
            .ok()
            .and_then(|raw| raw.trim().parse::<u16>().ok())
            .filter(|value| *value > 0)
            .unwrap_or(if config.enable_webui_mode && config.api_port > 0 {
                config.api_port
            } else {
                8080
            });
        // A development build gets its own data directory: two servers on one SQLite file corrupt it.
        let custom_data_dir =
            crate::utils::data_dir::override_dir(config.custom_data_dir.as_deref());
        Self {
            port,
            host: if config.enable_remote_access {
                "0.0.0.0".to_string()
            } else {
                "127.0.0.1".to_string()
            },
            webui_mode: config.enable_webui_mode,
            remote_mode: config.enable_webui_mode && config.enable_remote_access,
            custom_data_dir,
        }
    }
}

/// 桌面内置静态前端使用的固定回环配置。
#[derive(Clone, Debug)]
pub struct FrontendConfig {
    pub port: u16,
    pub host: String,
}

impl FrontendConfig {
    /// 桌面 WebView 始终从 127.0.0.1:13000 加载 Rust 托管的静态 SPA，与本机开发栈 3000 隔离。
    pub fn from_system_config(_config: &SystemConfig) -> Self {
        Self {
            port: DESKTOP_FRONTEND_PORT,
            host: "127.0.0.1".to_string(),
        }
    }
}

/// 配置管理器
pub struct ConfigManager {
    config_path: PathBuf,
}

impl ConfigManager {
    /// 创建配置管理器
    pub fn new(app: &AppHandle) -> Result<Self, String> {
        let config_dir = app
            .path()
            .app_config_dir()
            .map_err(|e| format!("Failed to get config dir: {}", e))?;

        // 确保配置目录存在
        fs::create_dir_all(&config_dir)
            .map_err(|e| format!("Failed to create config dir: {}", e))?;

        let config_path = config_dir.join("system_config.json");

        println!("📂 Config path: {:?}", config_path);

        Ok(Self { config_path })
    }

    /// 加载配置
    pub fn load(&self) -> SystemConfig {
        if let Ok(content) = fs::read_to_string(&self.config_path) {
            match serde_json::from_str(&content) {
                Ok(config) => {
                    println!("✅ Loaded config from file");
                    config
                }
                Err(e) => {
                    println!("⚠️  Failed to parse config: {}, using default", e);
                    SystemConfig::default()
                }
            }
        } else {
            println!("ℹ️  No config file found, using default");
            SystemConfig::default()
        }
    }

    /// 保存配置
    pub fn save(&self, config: &SystemConfig) -> Result<(), String> {
        let json = serde_json::to_string_pretty(config)
            .map_err(|e| format!("Failed to serialize config: {}", e))?;

        fs::write(&self.config_path, json).map_err(|e| format!("Failed to write config: {}", e))?;

        println!("✅ Config saved to {:?}", self.config_path);
        Ok(())
    }

    /// 重置为默认配置
    pub fn reset(&self) -> Result<(), String> {
        let default_config = SystemConfig::default();
        self.save(&default_config)?;
        println!("✅ Config reset to default");
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn default_config_has_auto_launch_enabled() {
        let config = SystemConfig::default();
        assert!(config.auto_launch_at_login);
        assert!(config.close_to_tray);
    }

    #[test]
    fn serde_round_trip_preserves_all_fields() {
        let config = SystemConfig::default();
        let json = serde_json::to_string(&config).unwrap();
        let deserialized: SystemConfig = serde_json::from_str(&json).unwrap();

        assert_eq!(
            config.auto_launch_at_login,
            deserialized.auto_launch_at_login
        );
        assert_eq!(config.close_to_tray, deserialized.close_to_tray);
        assert_eq!(config.enable_webui_mode, deserialized.enable_webui_mode);
        assert_eq!(config.global_shortcut, deserialized.global_shortcut);
        assert_eq!(config.voice_ptt_shortcut, deserialized.voice_ptt_shortcut);
        assert_eq!(
            config.inline_input_shortcut,
            deserialized.inline_input_shortcut
        );
    }

    #[test]
    fn serde_camel_case_field_names() {
        let config = SystemConfig::default();
        let json = serde_json::to_string(&config).unwrap();

        assert!(json.contains("autoLaunchAtLogin"));
        assert!(json.contains("closeToTray"));
        assert!(json.contains("enableWebUIMode"));
        assert!(!json.contains("auto_launch_at_login"));
    }

    #[test]
    fn deserialize_legacy_config_without_auto_launch() {
        let legacy_json = r#"{
            "enableWebUIMode": false,
            "enableRemoteAccess": false,
            "webuiPort": 3000,
            "apiPort": 25808,
            "requirePassword": true,
            "closeToTray": true,
            "configVersion": 1,
            "globalShortcut": "Option+Space",
            "appshotShortcut": "CommandOrControl+Shift+A",
            "appshotExcludedApps": [],
            "lockedUseEnabled": false
        }"#;

        let config: SystemConfig = serde_json::from_str(legacy_json).unwrap();
        assert!(
            config.auto_launch_at_login,
            "should default to true for legacy configs"
        );
    }

    #[test]
    fn backend_config_from_system_config() {
        let sys = SystemConfig {
            enable_webui_mode: true,
            enable_remote_access: true,
            api_port: 9999,
            ..Default::default()
        };

        let backend = BackendConfig::from_system_config(&sys);
        assert_eq!(backend.port, 9999);
        assert_eq!(backend.host, "0.0.0.0");
        assert!(backend.webui_mode);
        assert!(backend.remote_mode);
    }

    #[test]
    fn frontend_config_from_system_config_desktop_mode() {
        let sys = SystemConfig {
            webui_port: 4000,
            api_port: 8888,
            enable_remote_access: false,
            ..Default::default()
        };

        let frontend = FrontendConfig::from_system_config(&sys);
        assert_eq!(frontend.port, DESKTOP_FRONTEND_PORT);
        assert_eq!(frontend.host, "127.0.0.1");
    }

    #[test]
    fn frontend_config_from_system_config_webui_mode() {
        let sys = SystemConfig {
            enable_webui_mode: true,
            webui_port: 4000,
            api_port: 8888,
            ..Default::default()
        };

        let frontend = FrontendConfig::from_system_config(&sys);
        assert_eq!(frontend.port, DESKTOP_FRONTEND_PORT);
        assert_eq!(frontend.host, "127.0.0.1");
    }
}
