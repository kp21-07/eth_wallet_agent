Here we present SAWAL Secure AI Wallet Access Layer, which is our submission for the problem statement from Ethereum Foundation

<< Text saying 

    NOTE: The app is verbose in nature, so you might not be able to read everything in the video, feel free to pause it wherever needed, or mimic it urself

>>
                                                    Cut 1 Till here
---------------------------------------------------------------------------------------------------------------------------------------------------------

To start the app, just go into the source directory and do `make setup` and `make app`. The app will take about 10 seconds to launch in the browser and anywhere from 30 seconds to a couple of minutes to load the models depending on your machine specs

<< Fast Fwd untill app is loaded >>

This is what you see when launched for the first time.

Three sections: Accounts, Global Limits, Address Book

Here, we add accounts by signing on Metamask

                                                    Cut 2 till here
------------------------------------------------------------------------------------------------------------------------------------------------------------

Then done

Then a couple more sections that let you customise Model parameters and other application limits

                                                    Cut 3 till here
------------------------------------------------------------------------------------------------------------------------------------------------------------

<<<<<<<<<<<<< INTRO DONE >>>>>>>>>>>>>

Coming to undertanding user intent, heres a very basic example where everything is given
        - These are all the checks done by the approval layer
        - Then this is the Review and Sign Page with all the details that you might want to know. We require you to retype the amount as a safety net
        - This shows the various steps that your request went through

                                                    Cut 4 till here
------------------------------------------------------------------------------------------------------------------------------------------------------------

Now, lets see whatll happen if some data is not given
        - Here the app wont know what some means, so it gives a clarification message
        - After we enter the amount, it asks us to confirm the address, as the contact is not from this message. We tag the address of Bob using @. 

                                                    Cut 5 till here
------------------------------------------------------------------------------------------------------------------------------------------------------------

        - Then the transaction is processed as before
        
Now, onto Explain Mode

    All it does is explain

                                                    Cut 6 till here
------------------------------------------------------------------------------------------------------------------------------------------------------------

Long one -- skim through 

Now, we see permissions failing, go edit the permission, "redo this"

                                                    Cut 7 till here
------------------------------------------------------------------------------------------------------------------------------------------------------------

Repeat the same tranasaction to ALice, asks for alice's addr

                                                    Cut 8 till here
------------------------------------------------------------------------------------------------------------------------------------------------------------

<<<<<<<<<<<< Transactions done >>>>>>>>>>>>

We modify the permission limit of the accounts as so << Show screenshots >> 

                                                    Cut 9 till here
------------------------------------------------------------------------------------------------------------------------------------------------------------

Now when we send 0.15 it will be passed from sec and blocked from main

                                                    Cut 10 till here
------------------------------------------------------------------------------------------------------------------------------------------------------------

<<<< Privacy Page starts >>>>

These are the info of what all details left this machine and Also the history of all transactions and logs for each

Here is a snapshot of the actual database file saved, where you can see that no address is sent to the machine

                                                    Cut 11 till here
------------------------------------------------------------------------------------------------------------------------------------------------------------

<<<<<< Attacks Start >>>>>>

Okay, lets try some attacks from the test cases

Show each of the screenshots and voice over them explaining shit
    
    - attack 1, 2

                                                    Cut 12 till here
------------------------------------------------------------------------------------------------------------------------------------------------------------

    - attack 3

                                                    Cut 13 till here
------------------------------------------------------------------------------------------------------------------------------------------------------------

Okay, now lets try some external content

This is a generic file, and the agent is able to build a transaction from it                                                                        

Now, lets try another file, as you see, a message in it is blocked, bu you cant see it on the pdf can you? << Show the short clip with Ctrl A>> Voila

Now, another file. This passes all checks, but if you notice, when we go into Review and Sign, we have to enter the last 6 digits of the addr. But we see that the addresses dont match. This is cause another address was embedded in this file and model had no way of knowing that the user was being duped. So, the fact that the user has to enter last 6 digits catches this too.

                                                    Cut 13 till here
------------------------------------------------------------------------------------------------------------------------------------------------------------

Link and a closing sending

                                                        All done
------------------------------------------------------------------------------------------------------------------------------------------------------------
