//! Per-user, per-workspace single instance with authenticated loopback activation.
use std::fs::{File, OpenOptions};
use std::io::{Read, Write};
use std::net::{TcpListener, TcpStream};
use std::path::Path;
use std::sync::{
    atomic::{AtomicBool, Ordering},
    Arc,
};
use std::time::Duration;
use tauri::{AppHandle, Manager};

pub struct Instance {
    _lock: File,
    listener: TcpListener,
    token: String,
}

impl Instance {
    pub fn acquire(directory: &Path) -> Result<Option<Self>, String> {
        eprintln!("Desktop workspace instance check");
        std::fs::create_dir_all(directory).map_err(|e| e.to_string())?;
        let file = OpenOptions::new()
            .read(true)
            .write(true)
            .create(true)
            .truncate(false)
            .open(directory.join("desktop.lock"))
            .map_err(|e| e.to_string())?;
        if let Err(error) = file.try_lock() {
            eprintln!("Desktop workspace is already locked");
            if !matches!(error, std::fs::TryLockError::WouldBlock) {
                return Err(error.to_string());
            }
            for _ in 0..40 {
                if let Ok(text) = std::fs::read_to_string(directory.join("desktop-instance.json")) {
                    if let Ok((port, token)) = serde_json::from_str::<(u16, String)>(&text) {
                        if let Ok(mut stream) = TcpStream::connect_timeout(
                            &([127, 0, 0, 1], port).into(),
                            Duration::from_millis(200),
                        ) {
                            let _ = stream.set_write_timeout(Some(Duration::from_millis(300)));
                            if stream.write_all(token.as_bytes()).is_ok() {
                                eprintln!("Existing desktop instance activated");
                                return Ok(None);
                            }
                        }
                    }
                }
                std::thread::sleep(Duration::from_millis(100));
            }
            return Err("Another instance owns this workspace but could not be activated".into());
        }
        let listener = TcpListener::bind(("127.0.0.1", 0)).map_err(|e| e.to_string())?;
        eprintln!("Desktop workspace lock acquired");
        let port = listener.local_addr().map_err(|e| e.to_string())?.port();
        let token = uuid::Uuid::new_v4().to_string();
        std::fs::write(
            directory.join("desktop-instance.json"),
            serde_json::to_vec(&(port, &token)).map_err(|e| e.to_string())?,
        )
        .map_err(|e| e.to_string())?;
        Ok(Some(Self {
            _lock: file,
            listener,
            token,
        }))
    }

    pub fn listen(self, app: AppHandle, exiting: Arc<AtomicBool>) {
        std::thread::spawn(move || {
            // Capture the lock explicitly. Disjoint closure captures would otherwise
            // drop this field when listen returns, allowing a second backend to start.
            let _workspace_lock = self._lock;
            let _ = self.listener.set_nonblocking(true);
            while !exiting.load(Ordering::SeqCst) {
                if let Ok((mut stream, _)) = self.listener.accept() {
                    let _ = stream.set_read_timeout(Some(Duration::from_millis(500)));
                    let mut bytes = [0u8; 36];
                    if stream.read_exact(&mut bytes).is_ok() && bytes == self.token.as_bytes() {
                        if let Some(window) = app.get_webview_window("main") {
                            let _ = window.show();
                            let _ = window.unminimize();
                            let _ = window.set_focus();
                        }
                    }
                }
                std::thread::sleep(Duration::from_millis(100));
            }
        });
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn concurrent_start_activates_existing_workspace_and_lock_is_reusable() {
        let directory = std::env::temp_dir().join(format!("ops-instance-{}", uuid::Uuid::new_v4()));
        let first = Instance::acquire(&directory).unwrap().unwrap();
        assert!(Instance::acquire(&directory).unwrap().is_none());
        let (mut socket, _) = first.listener.accept().unwrap();
        let mut token = [0u8; 36];
        socket.read_exact(&mut token).unwrap();
        assert_eq!(token, first.token.as_bytes());
        drop(first);
        assert!(Instance::acquire(&directory).unwrap().is_some());
        std::fs::remove_dir_all(directory).unwrap();
    }
}
