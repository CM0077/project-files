# Scheduled backup

The cron worker checks for an active owner job before starting an opening run. After the close it requests dated report checks. Configure SCAN_REPOSITORY, SCAN_REPOSITORY_ID and the PROJECT_GITHUB_TOKEN secret in the private installation. Check that the ref, workflow filename, job and run title match the deployment. Never include the token in a repository.
