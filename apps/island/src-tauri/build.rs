use std::path::Path;

/// The data folders' names come from one place, core/buddy/folders.json, which the core reads too
/// (core/buddy/datadir.py). install.rs gets them as compile-time constants.
fn folder(json: &str, key: &str) -> String {
    let pat = format!("\"{key}\"");
    let rest = &json[json.find(&pat).unwrap_or_else(|| panic!("folders.json has no \"{key}\"")) + pat.len()..];
    let rest = &rest[rest.find('"').expect("folders.json: a string value") + 1..];
    rest[..rest.find('"').expect("folders.json: a closed string")].to_string()
}

fn main() {
    let path = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../../core/buddy/folders.json");
    println!("cargo:rerun-if-changed={}", path.display());
    let json = std::fs::read_to_string(&path).unwrap_or_else(|e| panic!("can't read {}: {e}", path.display()));
    for (key, var) in [
        ("dev", "ATLAS_DEV_FOLDER"),
        ("dev_legacy", "ATLAS_LEGACY_FOLDER"),
        ("installed", "ATLAS_INSTALLED_FOLDER"),
        ("install", "ATLAS_INSTALL_FOLDER"),
        ("moved_marker", "ATLAS_MOVED_MARKER"),
    ] {
        println!("cargo:rustc-env={var}={}", folder(&json, key));
    }
    tauri_build::build()
}
