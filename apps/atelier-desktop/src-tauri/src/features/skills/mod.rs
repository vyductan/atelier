pub mod agent_toggle;
pub mod changes;
pub mod commands;
pub mod disable;
pub mod content;
pub mod meta;
pub mod plugins;
pub mod symlinks;
pub mod updates;
pub mod usage;
pub mod workspaces;

/// Tests that point HOME at a temp folder hold this, so they never overlap.
#[cfg(test)]
pub(crate) static TEST_HOME: std::sync::Mutex<()> = std::sync::Mutex::new(());
