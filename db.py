
import mysql.connector
from dotenv import load_dotenv
import os

# Load database credentials from .env
load_dotenv()

# Database connection function
def get_db_connection():
    try:
        connection = mysql.connector.connect(
            host=os.getenv("DB_HOST"),
            port=int(os.getenv("DB_PORT", 3306)),
            user=os.getenv("DB_USER"),
            password=os.getenv("DB_PASSWORD"),
            database=os.getenv("DB_NAME")
        )

        return connection

    except mysql.connector.Error as error:
        print("Database connection failed:", error)
        return None


# Test database connection
if __name__ == "__main__":

    db = get_db_connection()

    if db and db.is_connected():
        print("Successfully connected to MySQL!")
        print("Database:", db.database)

        cursor = db.cursor()
        cursor.execute("SHOW TABLES")

        print("\nAvailable tables:")

        for table in cursor.fetchall():
            print(table[0])

        cursor.close()
        db.close()

        print("\nDatabase connection closed.")
