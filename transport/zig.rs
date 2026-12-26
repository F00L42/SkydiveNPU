//! Native launcher for Zig as a C toolchain for ring and Linux cross-linking.
//! Avoids cmd.exe quoting, argument length and escaping issues during linking.
use std::{env, process::{Command, ExitCode}};

fn main() -> ExitCode {
    let exe = env::current_exe().expect("tool path");
    let name = exe.file_stem().unwrap().to_string_lossy();
    let is_ar = name.ends_with("-ar");
    let mut zig = Command::new(env::var_os("SKYDIVE_ZIG").expect("SKYDIVE_ZIG"));
    if name == "dlltool" {
        zig.arg("dlltool");
    } else if is_ar {
        zig.arg("ar");
    } else {
        let target = if name.starts_with("arm64") {
            "aarch64-linux-gnu.2.28"
        } else {
            "x86_64-windows-gnu"
        };
        zig.args(["cc", "-target", target]);
    }
    for arg in env::args_os().skip(1) {
        // Override cc-rs target detection, and let Zig select its own builtins.
        let flag = arg.to_string_lossy();
        // On Windows, rustc puts long GNU linker command lines in a UTF-8
        // response file, one escaped flag per line. Keep path escaping intact.
        if let Some(file) = flag.strip_prefix('@').filter(|_| name == "arm64-cc") {
            let contents = std::fs::read_to_string(file).expect("read linker flags");
            let output = format!("{file}.zig");
            let flags: Vec<_> = contents.lines().filter_map(|line| match line {
                "-mfix-cortex-a53-843419" | "-lgcc" => None,
                "-lgcc_s" => Some("-lunwind"),
                other => Some(other),
            }).collect();
            std::fs::write(&output, flags.join("\n")).expect("write linker flags");
            zig.arg(format!("@{output}"));
            continue;
        }
        if flag == "--temp-prefix" {
            zig.arg("-t");
            continue;
        }
        if !is_ar && (flag.starts_with("--target=") || flag == "-lgcc") {
            continue;
        }
        // Zig 0.14 does not expose the GCC erratum workaround for Cortex-A53.
        // This target is for the Kunpeng server hosts.
        if flag == "-mfix-cortex-a53-843419" {
            continue;
        }
        if flag == "-lgcc_s" {
            zig.arg("-lunwind");
            continue;
        }
        zig.arg(arg);
    }
    let status = zig.status().expect("could not launch Zig");
    ExitCode::from(status.code().unwrap_or(1) as u8)
}
