//! Desktop backend ownership, bounded diagnostics and cooperative shutdown.
use crate::process_tree::{self, ProcessTree};
use serde::Serialize;
use std::fs::OpenOptions;
use std::io::{BufReader, Write};
use std::net::TcpListener;
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::{
    atomic::{AtomicBool, AtomicUsize, Ordering},
    Arc, Mutex,
};
use std::time::{Duration, Instant};
use tauri::{AppHandle, Emitter, Manager, State};

struct Process {
    child: Child,
    tree: ProcessTree,
}
pub struct BackendState {
    process: Mutex<Option<Process>>,
    operation: tokio::sync::Mutex<()>,
    pub directory: PathBuf,
    port: Mutex<u16>,
    token: String,
    pub exiting: Arc<AtomicBool>,
    error: Mutex<String>,
    attempts: AtomicUsize,
}

impl BackendState {
    pub fn new(directory: PathBuf, exiting: Arc<AtomicBool>) -> Self {
        Self {
            process: Mutex::new(None),
            operation: tokio::sync::Mutex::new(()),
            directory,
            port: Mutex::new(0),
            token: format!(
                "{}{}",
                uuid::Uuid::new_v4().simple(),
                uuid::Uuid::new_v4().simple()
            ),
            exiting,
            error: Mutex::new(String::new()),
            attempts: AtomicUsize::new(0),
        }
    }
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub struct BackendConfig {
    base_url: String,
    access_token: String,
}

fn allocate_port() -> Result<u16, String> {
    if let Ok(value) = std::env::var("OPS_AGENT_BACKEND_PORT") {
        let port = value.parse::<u16>().map_err(|_| "Invalid backend port")?;
        if port <= 30000 {
            return Err("Backend port must be above 30000".into());
        }
        TcpListener::bind(("127.0.0.1", port)).map_err(|_| "Backend port is already in use")?;
        return Ok(port);
    }
    for _ in 0..64 {
        let listener = TcpListener::bind(("127.0.0.1", 0)).map_err(|e| e.to_string())?;
        let port = listener.local_addr().map_err(|e| e.to_string())?.port();
        if port > 30000 {
            return Ok(port);
        }
    }
    Err("Unable to allocate a backend port".into())
}

fn capture(reader: impl std::io::Read + Send + 'static, path: PathBuf) {
    std::thread::spawn(move || {
        let mut reader = BufReader::new(reader);
        let mut buffer = [0u8; 4096];
        while let Ok(count) = std::io::Read::read(&mut reader, &mut buffer) {
            if count == 0 {
                break;
            }
            if let Ok(mut file) = OpenOptions::new().create(true).append(true).open(&path) {
                if file
                    .metadata()
                    .map(|m| m.len() > 2 * 1024 * 1024)
                    .unwrap_or(false)
                {
                    let _ = file.set_len(0);
                }
                let _ = file.write_all(&buffer[..count]);
            }
        }
    });
}

fn spawn(app: &AppHandle) -> Result<(), String> {
    let state = app.state::<BackendState>();
    let directory = &state.directory;
    std::fs::create_dir_all(directory.join("logs")).map_err(|e| e.to_string())?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        std::fs::set_permissions(directory, std::fs::Permissions::from_mode(0o700))
            .map_err(|e| e.to_string())?;
    }
    let port = {
        let mut port = state.port.lock().map_err(|_| "Backend state unavailable")?;
        if *port == 0 {
            *port = allocate_port()?;
        }
        *port
    };
    let control = directory.join("desktop-shutdown");
    if control.exists() {
        std::fs::remove_file(&control).map_err(|e| e.to_string())?;
    }
    let mut command;
    if cfg!(debug_assertions) {
        let root = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../..");
        let python = if cfg!(windows) {
            root.join(".venv/Scripts/python.exe")
        } else {
            root.join(".venv/bin/python")
        };
        command = Command::new(python);
        command.arg(root.join("src/app/main.py")).current_dir(root);
    } else {
        let name = if cfg!(windows) {
            "ops-agent-backend.exe"
        } else {
            "ops-agent-backend"
        };
        command = Command::new(
            app.path()
                .resource_dir()
                .map_err(|e| e.to_string())?
                .join("bin")
                .join(name),
        );
        command.current_dir(directory);
    }
    command
        .env("OPS_AGENT_PORT", port.to_string())
        .env("OPS_AGENT_BACKEND_PORT", port.to_string())
        .env("OPS_AGENT_HOST", "127.0.0.1")
        .env("OPS_AGENT_AUTH_DISABLED", "false")
        .env("OPS_AGENT_API_TOKEN", &state.token)
        .env("OPS_AGENT_DESKTOP", "true")
        .env("OPS_AGENT_DATA_DIR", directory)
        .env("OPS_AGENT_RELOAD", "false")
        .env("OPS_AGENT_PARENT_PID", std::process::id().to_string())
        .env("OPS_AGENT_SHUTDOWN_FILE", control)
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    if let Ok(legacy) = std::env::current_dir() {
        command.env("OPS_AGENT_LEGACY_DATA_DIR", legacy.join(".ops-agent"));
    }
    process_tree::prepare(&mut command);
    let mut child = command
        .spawn()
        .map_err(|e| format!("Unable to launch the backend: {e}"))?;
    let tree = match ProcessTree::attach(&child) {
        Ok(tree) => tree,
        Err(error) => {
            let _ = child.kill();
            let _ = child.wait();
            return Err(error);
        }
    };
    if let Some(stdout) = child.stdout.take() {
        capture(stdout, directory.join("logs/backend-stdout.log"));
    }
    if let Some(stderr) = child.stderr.take() {
        capture(stderr, directory.join("logs/backend-stderr.log"));
    }
    *state
        .process
        .lock()
        .map_err(|_| "Backend state unavailable")? = Some(Process { child, tree });
    *state
        .error
        .lock()
        .map_err(|_| "Backend state unavailable")? = String::new();
    Ok(())
}

async fn ready(state: &BackendState) -> Result<(), String> {
    let port = *state.port.lock().map_err(|_| "Backend state unavailable")?;
    let client = reqwest::Client::builder()
        .no_proxy()
        .timeout(Duration::from_millis(800))
        .build()
        .map_err(|e| e.to_string())?;
    let start = Instant::now();
    while start.elapsed() < Duration::from_secs(30) {
        if state.exiting.load(Ordering::SeqCst) {
            return Err("Desktop is shutting down".into());
        }
        {
            let mut guard = state
                .process
                .lock()
                .map_err(|_| "Backend state unavailable")?;
            let process = guard
                .as_mut()
                .ok_or("Backend is stopped. Retry startup or export diagnostics.")?;
            if process
                .child
                .try_wait()
                .map_err(|e| e.to_string())?
                .is_some()
            {
                return Err(
                    "Backend exited during startup. Export diagnostics for details.".into(),
                );
            }
        }
        if let Ok(response) = client
            .post(format!("http://127.0.0.1:{port}/api/auth/verify"))
            .bearer_auth(&state.token)
            .send()
            .await
        {
            if response.status() == reqwest::StatusCode::NO_CONTENT {
                return Ok(());
            }
        }
        tokio::time::sleep(Duration::from_millis(250)).await;
    }
    Err("Backend startup timed out. Retry startup or export diagnostics.".into())
}

async fn stop_process(state: &BackendState) {
    let mut process = state.process.lock().ok().and_then(|mut p| p.take());
    if let Some(ref mut process) = process {
        let _ = std::fs::write(state.directory.join("desktop-shutdown"), &state.token);
        let deadline = Instant::now() + Duration::from_secs(12);
        while Instant::now() < deadline {
            if process.child.try_wait().ok().flatten().is_some() {
                break;
            }
            tokio::time::sleep(Duration::from_millis(100)).await;
        }
        process.tree.terminate();
        let _ = process.child.kill();
        let _ = process.child.wait();
    }
}

pub async fn stop(app: &AppHandle) {
    let state = app.state::<BackendState>();
    let _operation = state.operation.lock().await;
    stop_process(&state).await;
}

pub fn launch(app: AppHandle) {
    if let Err(error) = spawn(&app) {
        if let Ok(mut value) = app.state::<BackendState>().error.lock() {
            *value = error;
        }
    }
    tauri::async_runtime::spawn(async move {
        let state = app.state::<BackendState>();
        publish_smoke_ready(&state).await;
        while !state.exiting.load(Ordering::SeqCst) {
            tokio::time::sleep(Duration::from_secs(2)).await;
            if std::env::var("OPS_AGENT_DESKTOP_SMOKE").as_deref() == Ok("true")
                && state.directory.join("desktop-smoke-exit").exists()
            {
                app.exit(0);
                return;
            }
            let crashed = state
                .process
                .lock()
                .map(|mut guard| {
                    guard
                        .as_mut()
                        .map(|p| p.child.try_wait().ok().flatten().is_some())
                        .unwrap_or(false)
                })
                .unwrap_or(false);
            if crashed {
                let _operation = state.operation.lock().await;
                stop_process(&state).await;
                let attempts = state.attempts.fetch_add(1, Ordering::SeqCst);
                if attempts < 3 && !state.exiting.load(Ordering::SeqCst) {
                    if let Err(error) = spawn(&app) {
                        if let Ok(mut value) = state.error.lock() {
                            *value = error;
                        }
                    }
                    publish_smoke_ready(&state).await;
                } else if let Ok(mut value) = state.error.lock() {
                    *value =
                        "Backend repeatedly crashed. Retry startup or export diagnostics.".into();
                }
                let _ = app.emit("desktop-backend-changed", attempts);
            }
        }
    });
}

async fn publish_smoke_ready(state: &BackendState) {
    if std::env::var("OPS_AGENT_DESKTOP_SMOKE").as_deref() == Ok("true")
        && ready(state).await.is_ok()
    {
        let port = state.port.lock().map(|p| *p).unwrap_or(0);
        let pid = state
            .process
            .lock()
            .ok()
            .and_then(|p| p.as_ref().map(|p| p.child.id()));
        let _ = std::fs::write(
            state.directory.join("desktop-smoke-ready.json"),
            serde_json::json!({"port":port,"pid":std::process::id(),"backendPid":pid}).to_string(),
        );
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn random_ports_are_local_and_above_reserved_range() {
        if std::env::var_os("OPS_AGENT_BACKEND_PORT").is_some() {
            return;
        }
        for _ in 0..5 {
            assert!(allocate_port().unwrap() > 30000);
        }
    }
}

#[tauri::command]
pub async fn backend_config(state: State<'_, BackendState>) -> Result<BackendConfig, String> {
    let _operation = state.operation.lock().await;
    if let Err(error) = ready(&state).await {
        if let Ok(mut message) = state.error.lock() {
            *message = error.clone();
        }
        return Err(error);
    }
    let port = *state.port.lock().map_err(|_| "Backend state unavailable")?;
    Ok(BackendConfig {
        base_url: format!("http://127.0.0.1:{port}"),
        access_token: state.token.clone(),
    })
}

#[tauri::command]
pub async fn restart_backend(app: AppHandle) -> Result<(), String> {
    let state = app.state::<BackendState>();
    let _operation = state.operation.lock().await;
    if state.exiting.load(Ordering::SeqCst) {
        return Err("Desktop is shutting down".into());
    }
    stop_process(&state).await;
    state.attempts.store(0, Ordering::SeqCst);
    spawn(&app)?;
    ready(&state).await
}

#[tauri::command]
pub fn desktop_diagnostics(state: State<'_, BackendState>) -> serde_json::Value {
    // Export metadata only. Raw logs may include remote responses or secrets.
    serde_json::json!({"version": env!("CARGO_PKG_VERSION"), "platform": std::env::consts::OS,
        "architecture": std::env::consts::ARCH, "error": state.error.lock().map(|e| e.clone()).unwrap_or_default(),
        "backendRunning": state.process.lock().map(|mut p| p.as_mut().map(|p| p.child.try_wait().ok().flatten().is_none()).unwrap_or(false)).unwrap_or(false),
        "logsAvailable": state.directory.join("logs/backend-stderr.log").exists(),
        "logDirectory": state.directory.join("logs").to_string_lossy(),
        "credentialProtection": if cfg!(windows) { "DPAPI" } else if cfg!(target_os="macos") { "Keychain" } else if state.directory.join("secret-service").exists() { "Secret Service" } else { "Owner-only local key file" }})
}
