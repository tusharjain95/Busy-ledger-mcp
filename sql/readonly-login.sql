-- A SQL Server login that can only read BUSY's databases. Run in SSMS as an administrator.
-- 1. Change the password. 2. Change the database name; repeat the second part for each company and year.
-- Works on SQL Server 2008 R2 and later. The server must allow "SQL Server and Windows Authentication mode".
USE [master];
IF NOT EXISTS (SELECT 1 FROM sys.server_principals WHERE name = N'busy_reader')
    CREATE LOGIN [busy_reader] WITH PASSWORD = N'CHANGE-this-Passw0rd', CHECK_POLICY = ON;
GO
USE [BusyComp0001_db12026];
IF NOT EXISTS (SELECT 1 FROM sys.database_principals WHERE name = N'busy_reader')
    CREATE USER [busy_reader] FOR LOGIN [busy_reader];
EXEC sp_addrolemember N'db_datareader', N'busy_reader';
DENY INSERT, UPDATE, DELETE, ALTER, EXECUTE TO [busy_reader];
GO
