//! Signed update checks and explicit operator-confirmed installation.
use std::sync::Mutex;
use std::time::Duration;
use tauri::{AppHandle, Emitter, State};
use tauri_plugin_updater::{Update, UpdaterExt};

#[derive(Default)]
pub struct UpdateState {
    update: Mutex<Option<Update>>,
    operation: tokio::sync::Mutex<()>,
}

#[tauri::command]
pub async fn check_update(
    app: AppHandle,
    state: State<'_, UpdateState>,
) -> Result<serde_json::Value, String> {
    let _operation = state
        .operation
        .try_lock()
        .map_err(|_| "An update operation is already running")?;
    *state
        .update
        .lock()
        .map_err(|_| "Update state unavailable")? = None;
    let update = app
        .updater_builder()
        .timeout(Duration::from_secs(20))
        .build()
        .map_err(|_| "Update signing configuration is unavailable")?
        .check()
        .await
        .map_err(|_| "Unable to check for updates. Check connectivity and release availability.")?;
    let result = match update.as_ref() {
        Some(update) => {
            serde_json::json!({"available":true,"version":update.version,"body":update.body})
        }
        None => serde_json::json!({"available":false}),
    };
    *state
        .update
        .lock()
        .map_err(|_| "Update state unavailable")? = update;
    Ok(result)
}

#[tauri::command]
pub async fn install_update(app: AppHandle, state: State<'_, UpdateState>) -> Result<(), String> {
    let _operation = state
        .operation
        .try_lock()
        .map_err(|_| "An update operation is already running")?;
    let update = state
        .update
        .lock()
        .map_err(|_| "Update state unavailable")?
        .take()
        .ok_or("Check for updates before installing")?;
    let mut downloaded: u64 = 0;
    let bytes = update
        .download(
            |count, total| {
                downloaded += count as u64;
                let _ = app.emit(
                    "desktop-update-progress",
                    serde_json::json!({"downloaded":downloaded,"total":total}),
                );
            },
            || {},
        )
        .await
        .map_err(|_| {
            "Update download or signature verification failed. The installed version was kept."
        })?;
    crate::backend::stop(&app).await;
    if update.install(bytes).is_err() {
        let _ = crate::backend::restart_backend(app.clone()).await;
        return Err("Unable to install the update. The current backend has been restarted.".into());
    }
    app.restart();
}
