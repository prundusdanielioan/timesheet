const { app, BrowserWindow } = require('electron');
const { spawn } = require('child_process');
const http = require('http');
const net = require('net');
const path = require('path');
const fs = require('fs');

let mainWindow = null;
let pythonProcess = null;
let serverUrl = null;

function getFreePort() {
  return new Promise((resolve, reject) => {
    const server = net.createServer();
    server.listen(0, '127.0.0.1', () => {
      const port = server.address().port;
      server.close(() => {
        resolve(port);
      });
    });
    server.on('error', reject);
  });
}

function getPythonExecutable() {
  const isWin = process.platform === 'win32';
  const venvPython = isWin
    ? path.join(__dirname, 'venv', 'Scripts', 'python.exe')
    : path.join(__dirname, 'venv', 'bin', 'python');

  if (fs.existsSync(venvPython)) {
    return venvPython;
  }
  return isWin ? 'python' : 'python3';
}

function startPythonBackend(port) {
  const pythonExec = getPythonExecutable();
  console.log(`Starting Python backend on port ${port} using: ${pythonExec}`);

  pythonProcess = spawn(pythonExec, ['app.py'], {
    cwd: __dirname,
    env: { ...process.env, PORT: port.toString(), PYTHONUNBUFFERED: '1' }
  });

  pythonProcess.stdout.on('data', (data) => {
    console.log(`[Python] ${data.toString().trim()}`);
  });

  pythonProcess.stderr.on('data', (data) => {
    console.error(`[Python Err] ${data.toString().trim()}`);
  });

  pythonProcess.on('close', (code) => {
    console.log(`Python process exited with code ${code}`);
  });
}

function waitForServer(url, callback, maxAttempts = 30) {
  let attempts = 0;

  const check = () => {
    attempts++;
    http.get(url, (res) => {
      console.log(`Server responded with status: ${res.statusCode}`);
      callback();
    }).on('error', () => {
      if (attempts < maxAttempts) {
        setTimeout(check, 500);
      } else {
        console.error('Flask server failed to start within timeout.');
      }
    });
  };

  check();
}

function createWindow(url) {
  mainWindow = new BrowserWindow({
    width: 1280,
    height: 850,
    minWidth: 900,
    minHeight: 600,
    title: 'Timesheet App',
    autoHideMenuBar: true,
    webPreferences: {
      nodeIntegration: false,
      contextIsolation: true
    }
  });

  mainWindow.loadURL(url);

  mainWindow.on('closed', () => {
    mainWindow = null;
  });
}

app.on('ready', async () => {
  try {
    const port = await getFreePort();
    serverUrl = `http://127.0.0.1:${port}`;
    console.log(`Allocated free port: ${port}`);
    startPythonBackend(port);
    waitForServer(serverUrl, () => {
      createWindow(serverUrl);
    });
  } catch (err) {
    console.error('Failed to acquire a free port:', err);
  }
});

app.on('window-all-closed', () => {
  if (process.platform !== 'darwin') {
    app.quit();
  }
});

app.on('activate', () => {
  if (mainWindow === null && serverUrl) {
    createWindow(serverUrl);
  }
});

app.on('will-quit', () => {
  if (pythonProcess) {
    console.log('Killing Python backend process...');
    pythonProcess.kill('SIGINT');
  }
});
