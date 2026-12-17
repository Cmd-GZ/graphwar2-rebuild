//! Pinned 2.0.60 test image. Use RVAs only after checking the file digest.
use std::ffi::c_void;
use std::fs;
use std::os::windows::ffi::OsStrExt;
use std::ptr;

#[link(name = "crypt32")]
extern "system" {
    fn CryptHashCertificate2(
        algorithm: *const u16,
        flags: u32,
        reserved: *mut c_void,
        bytes: *const u8,
        len: u32,
        hash: *mut u8,
        size: *mut u32,
    ) -> i32;
}
#[link(name = "kernel32")]
extern "system" {
    fn LoadLibraryExW(path: *const u16, file: *mut c_void, flags: u32) -> *const u8;
}

fn repo_root() -> std::path::PathBuf {
    let manifest_dir = std::path::Path::new(env!("CARGO_MANIFEST_DIR"));
    if manifest_dir.file_name().is_some_and(|name| name == "re") {
        if let Some(parent) = manifest_dir.parent() {
            if parent.join("Cargo.toml").is_file() {
                return parent.to_path_buf();
            }
        }
    }
    manifest_dir.to_path_buf()
}

pub(super) fn image() -> *const u8 {
    let rel = ".reference/windows/graphwarrust-2.0.60.dll";
    let candidate = if std::path::Path::new(rel).exists() {
        std::path::PathBuf::from(rel)
    } else {
        repo_root().join(rel)
    };
    let path = fs::canonicalize(candidate).unwrap();
    let data = fs::read(&path).unwrap();
    let mut digest = [0u8; 32];
    let mut size = digest.len() as u32;
    let algorithm: Vec<_> = "SHA256\0".encode_utf16().collect();
    // SAFETY: inputs and the output buffer live through this synchronous Win32 call.
    let success = unsafe {
        CryptHashCertificate2(
            algorithm.as_ptr(),
            0,
            ptr::null_mut(),
            data.as_ptr(),
            data.len().try_into().unwrap(),
            digest.as_mut_ptr(),
            &mut size,
        )
    };
    assert_ne!(success, 0, "{}", std::io::Error::last_os_error());
    assert_eq!(size, 32);
    let digest: String = digest.iter().map(|b| format!("{b:02x}")).collect();
    assert_eq!(
        digest,
        "ab490af6686122487656966997c4bae396098dd18fb4af67213d4f5236b69fb8"
    );
    let path: Vec<_> = path.as_os_str().encode_wide().chain([0]).collect();
    // SAFETY: use the pinned PE with an absolute path. Search only its directory and
    // the default DLL directories. Keep the mapping alive for the whole process.
    let image = unsafe { LoadLibraryExW(path.as_ptr(), ptr::null_mut(), 0x1100) };
    assert!(!image.is_null(), "{}", std::io::Error::last_os_error());
    image
}
