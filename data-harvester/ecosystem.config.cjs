module.exports = {
  apps: [
    {
      name: "stockpulse-kis-harvester",
      script: "dist/src/index.js",
      cwd: __dirname,
      autorestart: true,
      restart_delay: 5000,
      max_restarts: 10,
      time: true,
      env: {
        NODE_ENV: "production",
        KIS_HARVESTER_CONFIG: "./config.json"
      }
    }
  ]
};
