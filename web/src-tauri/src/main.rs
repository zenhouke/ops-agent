#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]
mod backend;
mod instance;
mod process_tree;
mod updates;

use std::sync::{
    atomic::{AtomicBool, Ordering},
    Arc,
};
use tauri::Manager;

fn main() {
    let context = tauri::generate_context!();
    let directory = std::env::var_os("OPS_AGENT_DATA_DIR")
        .map(std::path::PathBuf::from)
        .unwrap_or_else(|| {
            dirs::data_dir()
                .expect("Application data directory unavailable")
                .join(&context.config().identifier)
        });
    let directory = if directory.is_absolute() {
        directory
    } else {
        std::env::current_dir()
            .expect("Working directory unavailable")
            .join(directory)
    };
    // Acquire ownership before constructing a WebView. A second launch must not
    // wait for GUI initialization or spawn any backend process.
    let instance = match instance::Instance::acquire(&directory)
        .expect("Unable to acquire desktop workspace")
    {
        Some(instance) => instance,
        None => return,
    };
    let app = tauri::Builder::default()
        .plugin(tauri_plugin_updater::Builder::new().build())
        .setup(move |app| {
            let exiting = Arc::new(AtomicBool::new(false));
            let state = backend::BackendState::new(directory, exiting.clone());
            app.manage(state);
            app.manage(updates::UpdateState::default());
            instance.listen(app.handle().clone(), exiting);
            backend::launch(app.handle().clone());
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            backend::backend_config,
            backend::restart_backend,
            backend::desktop_diagnostics,
            updates::check_update,
            updates::install_update
        ])
        .build(context)
        .expect("Unable to initialize the desktop application");
    app.run(|app, event| {
        if let tauri::RunEvent::ExitRequested { api, .. } = event {
            if let Some(state) = app.try_state::<backend::BackendState>() {
                if !state.exiting.swap(true, Ordering::SeqCst) {
                    api.prevent_exit();
                    let handle = app.clone();
                    tauri::async_runtime::spawn(async move {
                        backend::stop(&handle).await;
                        handle.exit(0);
                    });
                }
            }
        }
    });
}
