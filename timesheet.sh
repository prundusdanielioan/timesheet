#!/bin/bash

# Navigate to project directory
APP_DIR="/Users/prundusdaniel/timesheet_app"

if [ ! -d "$APP_DIR" ]; then
    echo "Error: Directory $APP_DIR does not exist."
    exit 1
fi

cd "$APP_DIR" || exit 1

# Execute npm start
npm start
