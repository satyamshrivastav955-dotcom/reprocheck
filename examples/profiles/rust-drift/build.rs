use std::time::{SystemTime, UNIX_EPOCH};

fn main() {
    // A build script that reads the clock: the classic nondeterminism source.
    let now = SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_nanos();
    println!("cargo:rustc-env=BUILD_STAMP={now}");
}
