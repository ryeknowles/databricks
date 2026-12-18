# Create a workspace in a project that's already in the enforced perimeter.
# Remove this when the workspace is running.
# docs/use-cases.md#creating-workspaces-inside-the-perimeter

classic_compute = {
  enabled            = true
  workspace_creation = true
}
