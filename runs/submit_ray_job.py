from ray.job_submission import JobSubmissionClient, JobStatus
import time

# 1. Connect to the Ray Dashboard HTTP endpoint on the head node
client = JobSubmissionClient("http://dr-e887fc35b8f7e1b9.ums.maine.edu:8265")

# 2. Submit job using uv run as the entrypoint
script = "hypercp_deployment.run"
# script_parameters = "/mnt/shared/datasets/vdiup.ess/cfg/VDIUP_ESS_Socheongcho_D01.toml --debug-driver"  # --debug-workers"
# script_parameters = "/mnt/shared/datasets/vdiup.ess/cfg/VDIUP_ESS_ASIT_D02.toml --debug-driver"  # --debug-workers"
script_parameters = "/mnt/shared/datasets/vdiup.ess/cfg/VDIUP_ESS_AAOT_D01.toml --debug-driver"  # --debug-workers"
job_id = client.submit_job(
    # Command executed on the head node inside the uploaded working directory
    entrypoint=f"uv run -m {script} {script_parameters}",
    runtime_env={
        # Path to local directory containing main.py, pyproject.toml, and uv.lock
        "working_dir": "../",
        "env_vars": {"MY_ENV_VAR": "production"},
    }
)
print(f"Submitted Job ID: {job_id}")

# 3. Stream remote logs until job completes
try:
    printed_length = 0
    while True:
        status = client.get_job_status(job_id)
        logs = client.get_job_logs(job_id)

        # Print only the newly added log text
        if len(logs) > printed_length:
            print(logs[printed_length:], end="", flush=True)
            printed_length = len(logs)

        # Exit when the job completes
        if status in {JobStatus.SUCCEEDED, JobStatus.FAILED, JobStatus.STOPPED}:
            break

        time.sleep(1)

    print(f"\nJob completed with status: {status}")

except KeyboardInterrupt:
    try:
        # Prompt for explicit confirmation
        confirm = input("Are you sure you want to cancel active jobs? [y/N]: ").strip().lower()
    except KeyboardInterrupt:
        # User pressed Ctrl+C again at the prompt
        confirm = "n"

    if confirm in ("y", "yes"):
        # Cancel all jobs (if needed)
        for job in client.list_jobs():
            if job.status.is_terminal():
                continue
            print(f"Stopping job {job.submission_id}, {job.status}")
            client.stop_job(job.submission_id)
    else:
        print("Exiting while leaving active jobs running. Use the Ray Dashboard to monitor the jobs.")
