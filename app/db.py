import os
from datetime import datetime, timezone
from pathlib import Path
from sqlalchemy import create_engine, MetaData, Table, Column, Integer, BigInteger, String, Text, Date, DateTime, ForeignKey, UniqueConstraint, Boolean, JSON, CheckConstraint
from sqlalchemy.orm import sessionmaker
from dotenv import load_dotenv
load_dotenv()
URL=os.environ.get('DATABASE_URL')
if not URL: raise RuntimeError('DATABASE_URL is required. Copy .env.example to .env.')
if not URL.startswith(('postgresql+psycopg://','sqlite://')): raise RuntimeError('Use postgresql+psycopg:// (SQLite only for tests).')
if URL.startswith('sqlite://') and os.getenv('ALLOW_SQLITE_TEST')!='1': raise RuntimeError('SQLite is for tests only.')
engine=create_engine(URL,pool_pre_ping=True,connect_args={'check_same_thread':False} if URL.startswith('sqlite') else {})
if URL.startswith('sqlite'):
 from sqlalchemy import event
 @event.listens_for(engine,'connect')
 def fk(dbapi, rec): dbapi.execute('PRAGMA foreign_keys=ON')
Session=sessionmaker(engine)
metadata=MetaData()

def now(): return datetime.now(timezone.utc)
def col(n,t,nullable=False,**kw): return Column(n,t,nullable=nullable,**kw)
def fk(n,target,nullable=False): return Column(n,Integer,ForeignKey(target+'.id',ondelete='RESTRICT'),nullable=nullable)
def table(name,*cols): return Table(name,metadata,Column('id',Integer,primary_key=True),*cols,col('created_at',DateTime(timezone=True),default=now),col('updated_at',DateTime(timezone=True),default=now,onupdate=now))
users=table('users',col('username',String(80),unique=True),col('display_name',String(80)),col('password_hash',Text),col('active',Boolean,default=True))
sessions=table('sessions',fk('user_id','users'),col('token_hash',String(64),unique=True),col('expires_at',DateTime(timezone=True)))
properties=table('properties',col('name',String(120)),col('address',Text,default=''),col('note',Text,default=''))
units=table('units',fk('property_id','properties'),col('number',String(30)),col('floor',String(30),default=''),col('note',Text,default=''),UniqueConstraint('property_id','number'))
tenants=table('tenants',col('name',String(120)),col('phone',String(80),default=''),col('note',Text,default=''))
leases=table('leases',fk('unit_id','units'),fk('tenant_id','tenants'),fk('previous_lease_id','leases',True),col('start_date',Date,True),col('end_date',Date,True),col('deposit',BigInteger,True),col('rent',BigInteger,True),col('fee',BigInteger,True),col('agreed_total',BigInteger,True),col('due_day',Integer,True),col('status',String(30),default='active'),col('note',Text,default=''))
renewals=table('renewals',fk('lease_id','leases'),col('intent',String(30),default='unknown'),col('stage',String(30),default='open'),col('contact_date',Date,True),col('next_date',Date,True),col('proposed_deposit',BigInteger,True),col('proposed_rent',BigInteger,True),col('proposed_fee',BigInteger,True),col('note',Text,default=''),fk('assigned_to','users',True),UniqueConstraint('lease_id'))
renewal_events=table('renewal_events',fk('renewal_id','renewals'),col('event_date',Date),col('intent',String(30)),col('stage',String(30)),col('note',Text),fk('user_id','users'))
charges=table('charges',fk('lease_id','leases'),col('month',String(7)),col('due_date',Date,True),col('amount',BigInteger),col('note',Text,default=''),UniqueConstraint('lease_id','month'))
transactions=table('transactions',col('date',Date),col('direction',String(10)),col('amount',BigInteger),col('payer',String(150),default=''),col('category',String(80),default=''),col('note',Text,default=''),col('source_key',String(64),True,unique=True))
allocations=table('allocations',fk('transaction_id','transactions'),fk('charge_id','charges'),col('amount',BigInteger),UniqueConstraint('transaction_id','charge_id'))
utilities=table('utilities',fk('unit_id','units'),col('kind',String(30)),col('customer_no',String(120),default=''),col('meter_no',String(120),default=''),col('provider',String(120),default=''),col('note',Text,default=''))
readings=table('readings',fk('utility_id','utilities'),col('reading_date',Date),col('value',String(40)),col('note',Text,default=''))
messages=table('messages',fk('unit_id','units'),fk('lease_id','leases',True),col('message_date',Date),col('channel',String(30)),col('direction',String(20)),col('body',Text),col('note',Text,default=''),fk('user_id','users'))
tasks=table('tasks',fk('unit_id','units'),col('title',String(200)),col('kind',String(40)),col('status',String(30)),col('due_date',Date,True),col('cost',BigInteger,True),fk('assigned_to','users',True),col('note',Text,default=''))
settlements=table('settlements',fk('lease_id','leases'),col('move_date',Date),col('deposit',BigInteger),col('items',JSON),col('refund',BigInteger),col('status',String(30)),col('note',Text,default=''))
files=table('files',fk('unit_id','units'),fk('lease_id','leases',True),fk('reading_id','readings',True),fk('task_id','tasks',True),col('kind',String(30)),col('category',String(80),default=''),col('purpose',String(80),default=''),col('captured_at',String(35),True),col('capture_source',String(30),default='unknown'),col('title',String(200)),col('note',Text,default=''),col('storage_key',String(80),unique=True),col('mime',String(80)),col('size',BigInteger),fk('user_id','users'))
audit=table('audit',fk('user_id','users'),col('entity',String(40)),col('entity_id',Integer),fk('unit_id','units',True),col('action',String(40)),col('summary',Text),col('changes',JSON,default=dict))
legacy=table('legacy',fk('unit_id','units',True),col('source',String(120)),col('sheet',String(120)),col('row_number',Integer),col('payload',JSON),col('source_key',String(64),unique=True))
