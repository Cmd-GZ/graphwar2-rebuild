//! Application version helpers.

/// Full semantic version string of the release build.
pub const FULL_VERSION: &str = "2.0.60";

/// Returns the full game version string.
pub fn graphwar_version_get_full_version() -> String {
    let (major, minor) = FULL_VERSION.rsplit_once('.').unwrap();
    let mut version = String::from(major);
    version.push('.');
    version.push_str(minor);
    version
}
