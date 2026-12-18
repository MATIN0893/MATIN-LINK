# User Guide

1. Start MATIN Desktop Commander.
2. Review allowed roots in the Settings tab.
3. Use Dashboard to start or stop the local server.
4. Configure local HTTP clients with their secure credential mechanism. The
   token is stored in `settings.json` protected by current-user Windows DPAPI;
   do not copy it into shared configuration.
5. Close the window to minimize to the tray; use Quit in the tray menu to stop the server and application.

Destructive file and process operations are disabled or require confirmation. The API is available only on loopback and is not exposed to the network.
