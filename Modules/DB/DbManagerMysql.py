import mysql.connector
from mysql.connector import Error
import json


def adapt_list_to_JSON(lst):
    return json.dumps(lst)


def convert_JSON_to_list(data):
    return json.loads(data)


class DatabaseMysqlmgr:
    def __init__(self, database):
        """Initialize MySQL connection parameters"""
        self.host = "localhost"
        self.user = "root"
        self.password = "cairo$123"
        self.database = database

    def get_connection(self):
        return mysql.connector.connect(
            host=self.host,
            user=self.user,
            password=self.password,
            database=self.database
        )

    def execute(self, sqlstmt):
        conn = None
        cursor = None
        try:
            conn = self.get_connection()
            cursor = conn.cursor()
            cursor.execute(sqlstmt)
            conn.commit()
            return True
        except Error as e:
            print(f"During execution Error executing statement: {e}")
            return False
        finally:
            if cursor:
                try:
                    cursor.close()
                except Exception:
                    pass
            if conn:
                try:
                    conn.close()
                except Exception:
                    pass

    def insert(self, query, data):
        conn = None
        cursor = None
        try:
            conn = self.get_connection()
            cursor = conn.cursor()
            cursor.execute(query, data)
            conn.commit()
            return True
        except Error as e:
            print(f" During insert Error inserting data: {e}")
            return False
        finally:
            if cursor:
                try:
                    cursor.close()
                except Exception:
                    pass
            if conn:
                try:
                    conn.close()
                except Exception:
                    pass

    def select(self, sqlstmt):
        conn = None
        cursor = None
        try:
            conn = self.get_connection()
            cursor = conn.cursor()
            cursor.execute(sqlstmt)
            result = cursor.fetchall()
            return result
        except Error as e:
            print(f"Error selecting data: {e}")
            return []
        finally:
            if cursor:
                try:
                    cursor.close()
                except Exception:
                    pass
            if conn:
                try:
                    conn.close()
                except Exception:
                    pass
