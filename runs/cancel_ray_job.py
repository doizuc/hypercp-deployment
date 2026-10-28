from ray.job_submission import JobSubmissionClient, JobStatus
from time import sleep
job_submission_id = "raysubmit_4eyMAiYnmihqwtfB"

client = JobSubmissionClient("http://dr-e887fc35b8f7e1b9.ums.maine.edu:8265")
client.stop_job(job_submission_id)
sleep(1)
print(f"Job {job_submission_id} status: {client.get_job_status(job_submission_id)}")