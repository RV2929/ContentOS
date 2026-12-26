import { defineRailway, project, service, volume } from "railway/iac";

export default defineRailway(() => {
  const data = volume("contentos-data", {
    sizeMB: 10240,
  });

  const contentos = service("contentos", {
    build: {
      builder: "DOCKERFILE",
      dockerfilePath: "Dockerfile",
    },
    start: "/app/start.sh",
    healthcheck: "/api/health",
    healthcheckTimeout: 30,
    volumeMounts: {
      "/data": data,
    },
    env: {
      DATA_DIR: "/data",
      CLIPS_BASE_DIR: "/data/clips",
      DOWNLOADS_DIR: "/data/downloads",
      RAILWAY_RUN_UID: "0",
    },
  });

  return project("ContentOS", {
    resources: [contentos, data],
  });
});
