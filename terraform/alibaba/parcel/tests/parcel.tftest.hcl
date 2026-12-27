mock_provider "alicloud" {
  mock_data "alicloud_account" {
    defaults = { id = "1234567890123456" }
  }
}

variables {
  generation    = "1234567890abcdef1234567890abcdef"
  account       = "1234567890123456"
  region        = "ap-southeast-1"
  puzzle_bucket = "example-instancer-puzzles"
}

run "private_parcel" {
  command = plan

  assert {
    condition     = alicloud_oss_bucket_object.parcel.key == "parcels/${var.generation}.txt" && alicloud_oss_bucket_object.parcel.acl == "private"
    error_message = "Expected one private generation-specific object."
  }
}

run "wrong_account" {
  command = plan
  variables {
    account = "9999999999999999"
  }
  expect_failures = [alicloud_oss_bucket_object.parcel]
}
